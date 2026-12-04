"""WP2.5 Pass 3: collect explicit declarations and reject unsupported M2 declaration forms."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import replace
import re
from typing import Any

from src.hir.associations import (
    CollectedAccessibilityRecord,
    CollectedImportRecord,
    CollectedUseRecord,
)
from src.hir.guards import Proof, evaluate_guard_in_build
from src.hir.semantic_builder import (
    CellKey,
    CollectedCommonBlockRecord,
    CollectedCrayPointerRecord,
    CollectedDataStmtRecord,
    CollectedDeclArm,
    CollectedDerivedTypeRecord,
    CollectedEquivalenceGroupRecord,
    CollectedEquivalenceItem,
    CollectedFormatRecord,
    CollectedImplicitRule,
    CollectedInterfaceProcedure,
    CollectedInterfaceRecord,
    CollectedNamelistRecord,
    CollectedSaveStmtRecord,
    CollectedStmtFuncRecord,
    CollectedTypeBindingRecord,
    CollectedTypeMemberRecord,
    SemanticBuilder,
    SourceDimSpec,
    StageToken,
    is_assignment_shaped_data_stmt,
    normalize_derived_type_spelling,
    source_decl_dimensions,
    source_array_subscripts,
    source_field,
    source_scalar_bool,
    source_scalar_int,
    source_scalar_str,
    source_single_field,
)
from src.hir.semantic_values import EntityID, EntityKind, FileID, GuardID, NodeID, OriginID, ScopeID, ScopeKind, TypeID
from src.hir.source_model import (
    NoSourceValue,
    SourceChild,
    SourceChoice,
    SourceMappingEntry,
    SourceMappingValue,
    SourceMacroDefineEvent,
    SourceMacroUndefEvent,
    SourceNode,
    SourceNodeKind,
    SourceScalarValue,
    SourceSequenceValue,
    SourceTextEvent,
    SourceToken,
    SourceTokenSlice,
    SourceTypeSelectorSyntax,
    SourceUnitBodySyntax,
    iter_source_nested_stmt_ids,
)
from src.passes.infrastructure import (
    DiagnosticCollector,
    Pass,
    PassContext,
    PassResult,
    flags_for_file,
)
from src.passes.scope_collect import (
    extract_interface_procs_from_source,
    iter_unit_body_nodes,
    normalize_complex_star_kind,
)

_SUPPORTED_DECL_TYPES = frozenset({
    "INTEGER",
    "REAL",
    "DOUBLE PRECISION",
    "LOGICAL",
    "CHARACTER",
    "COMPLEX",
    "DOUBLE COMPLEX",
    "BYTE",
    "INTRINSIC",
    "PROCEDURE",
})
_SUPPORTED_ATTRS = frozenset({
    "PARAMETER",
    "DIMENSION",
    "OPTIONAL",
    "VALUE",
    "EXTERNAL",
    "INTRINSIC",
    "PUBLIC",
    "PRIVATE",
    "INTENT(IN)",
    "INTENT(OUT)",
    "INTENT(INOUT)",
    "ALLOCATABLE",
    "POINTER",
    "TARGET",
    "CONTIGUOUS",
    "SAVE",
    "VOLATILE",
    "ASYNCHRONOUS",
    "PROTECTED",
})


def _is_supported_decl_type(var_type: str) -> bool:
    return (
        var_type in _SUPPORTED_DECL_TYPES
        or var_type.startswith("TYPE(")
        or var_type.startswith("CLASS(")
    )


def _collect_derived_type(
    builder: SemanticBuilder,
    node: SourceNode,
    scope_id: ScopeID,
    dc: DiagnosticCollector,
) -> None:
    raw_tname = source_scalar_str(node, "name").strip()
    tname = raw_tname.lower()
    if not tname:
        return
    tguard = builder.node_guard(node.node_id)
    type_eid = EntityID(
        kind=EntityKind.DERIVED_TYPE,
        scope=scope_id,
        declaration_node=node.node_id,
        item_position=0,
    )
    type_id = TypeID(defining_entity=type_eid, declaration_node=node.node_id)
    builder.set_entity_name(type_eid, raw_tname)
    builder.associate_node_record(node.node_id, type_eid)

    access = source_scalar_str(node, "access").strip().upper()
    if access in ("PUBLIC", "PRIVATE"):
        builder.add_accessibility_record(
            CollectedAccessibilityRecord(
                scope_id=scope_id,
                node_id=node.node_id,
                access=access,
                names=(tname,),
                guard=tguard,
            )
        )

    members: list[CollectedTypeMemberRecord] = []

    def _visit_members(item: object) -> None:
        if isinstance(item, SourceChild):
            if not builder.has_source_node(item.node_id):
                return
            mnode = builder.source_node(item.node_id)
            mtag = mnode.node_id.structural_path[1] if len(mnode.node_id.structural_path) > 1 else ""
            if mtag != "TypeMember":
                return
            raw_mname = source_scalar_str(mnode, "name").strip()
            mname = raw_mname.lower()
            if not mname:
                return
            raw_m_vtype = source_scalar_str(mnode, "var_type").strip()
            m_vt_upper = raw_m_vtype.upper()
            m_attrs_raw = _extract_attributes(mnode)
            m_pass_arg = source_scalar_str(mnode, "pass_arg").strip().lower()
            if (
                m_vt_upper.startswith("PROCEDURE")
                or mname == "pass"
                or any(a.upper().startswith(("PASS", "PROCEDURE")) for a in m_attrs_raw)
            ):
                mtoks = [t.lower() for t in _event_tokens_for_span(builder, mnode.origin)]
                if "::" in mtoks:
                    colon_idx = mtoks.index("::")
                    pre_cc = mtoks[:colon_idx]
                    post_cc = mtoks[colon_idx + 1:]
                    for ti in range(len(pre_cc) - 3):
                        if (
                            pre_cc[ti] == "pass"
                            and pre_cc[ti + 1] == "("
                            and pre_cc[ti + 3] == ")"
                        ):
                            if not m_pass_arg:
                                m_pass_arg = pre_cc[ti + 2]
                            break
                    if (
                        m_pass_arg
                        and mname == m_pass_arg
                        and mname in pre_cc
                        and mname not in post_cc
                    ):
                        return
            m_is_proc = False
            m_proc_iface = ""
            if (
                m_vt_upper == "PROCEDURE"
                or (m_vt_upper.startswith("PROCEDURE(") and m_vt_upper.endswith(")"))
                or (m_vt_upper.startswith("PROCEDURE_TYPE(") and m_vt_upper.endswith(")"))
            ):
                m_is_proc = True
                if m_vt_upper.startswith("PROCEDURE(") and m_vt_upper.endswith(")"):
                    m_proc_iface = raw_m_vtype[10:-1].strip().lower()
                elif m_vt_upper.startswith("PROCEDURE_TYPE(") and m_vt_upper.endswith(")"):
                    m_proc_iface = f"__type__:{raw_m_vtype[15:-1].strip()}"
                m_vtype = "PROCEDURE"
            else:
                m_vtype = normalize_derived_type_spelling(m_vt_upper)
            if not m_proc_iface:
                for ma in m_attrs_raw:
                    mau = ma.upper()
                    if mau.startswith("PROCEDURE(") and mau.endswith(")"):
                        m_is_proc = True
                        m_proc_iface = ma[10:-1].strip().lower() or m_proc_iface
                    elif mau.startswith("PROCEDURE_TYPE(") and mau.endswith(")"):
                        m_is_proc = True
                        m_proc_iface = f"__type__:{ma[15:-1].strip()}"
                    elif mau == "PROCEDURE":
                        m_is_proc = True
            m_kind = source_scalar_int(mnode, "kind", 0)
            if m_vtype == "BYTE":
                m_vtype = "INTEGER"
                if m_kind == 0:
                    m_kind = 1
            elif m_vtype == "DOUBLEPRECISION":
                m_vtype = "DOUBLE PRECISION"
            elif m_vtype == "DOUBLECOMPLEX":
                m_vtype = "DOUBLE COMPLEX"
            m_kname = source_scalar_str(mnode, "kind_name").strip().lower()
            m_ks_node: NodeID | None = None
            m_ks_tok = ""
            ks_fld = source_single_field(mnode, "kind_selector")
            if isinstance(ks_fld, SourceTypeSelectorSyntax):
                if isinstance(ks_fld.expression, SourceChild):
                    m_ks_node = ks_fld.expression.node_id
                elif isinstance(ks_fld.expression, SourceToken):
                    m_ks_tok = ks_fld.expression.spelling.strip()
            m_kind, m_ks_tok = normalize_complex_star_kind(m_vtype, m_kind, m_ks_tok, ks_fld)
            m_clen = source_scalar_int(mnode, "char_len", 0)
            m_clen_name = source_scalar_str(mnode, "length_name").strip().lower()
            m_clen_inq = source_scalar_str(mnode, "length_inquiry").strip().lower()
            m_clen_expr_node: NodeID | None = None
            m_clen_assumed = False
            m_clen_deferred = source_scalar_bool(mnode, "length_deferred", False)
            ls_fld = source_single_field(mnode, "length_selector")
            if isinstance(ls_fld, SourceTypeSelectorSyntax):
                ls_expr = ls_fld.expression
                first = (
                    ls_expr.items[0]
                    if isinstance(ls_expr, SourceSequenceValue) and ls_expr.items
                    else ls_expr
                )
                if isinstance(first, SourceChild):
                    m_clen_expr_node = first.node_id
                elif isinstance(first, SourceToken):
                    tok_s = first.spelling.strip()
                    if tok_s == "*":
                        m_clen_assumed = True
                    elif tok_s == ":":
                        m_clen_deferred = True
                    elif tok_s.isdigit():
                        m_clen = int(tok_s)
                elif m_vtype == "CHARACTER" and m_clen <= 0 and not m_clen_name and not m_clen_inq:
                    def _slice_has_tok(items: object, tok: str) -> bool:
                        if not isinstance(items, (tuple, list)):
                            return False
                        for it in items:
                            if isinstance(it, SourceToken) and it.spelling.strip() == tok:
                                return True
                            if isinstance(it, SourceTokenSlice) and it.token.spelling.strip() == tok:
                                return True
                            if isinstance(it, SourceSequenceValue) and _slice_has_tok(it.items, tok):
                                return True
                        return False
                    if _slice_has_tok(ls_fld.source_slices, ":"):
                        m_clen_deferred = True
                    elif _slice_has_tok(ls_fld.source_slices, "*"):
                        m_clen_assumed = True
            cl_expr_fld = source_single_field(mnode, "length_expr")
            if m_clen_expr_node is None and isinstance(cl_expr_fld, SourceChild):
                m_clen_expr_node = cl_expr_fld.node_id
            m_dims = source_decl_dimensions(mnode, mnode)
            if not _validate_decl_dims(
                builder, m_dims, mnode.node_id, raw_mname, dc, is_dummy=False
            ):
                return
            init_fld = source_single_field(mnode, "initial_value")
            init_nid = init_fld.node_id if isinstance(init_fld, SourceChild) else None
            comp_eid = EntityID(
                kind=EntityKind.PROCEDURE if m_is_proc else EntityKind.DATA,
                scope=scope_id,
                declaration_node=mnode.node_id,
                item_position=len(members),
            )
            builder.set_entity_name(comp_eid, raw_mname)
            builder.associate_node_record(mnode.node_id, comp_eid)
            members.append(
                CollectedTypeMemberRecord(
                    entity_id=comp_eid,
                    name=mname,
                    raw_name=raw_mname,
                    node_id=mnode.node_id,
                    guard=builder.node_guard(mnode.node_id),
                    var_type=m_vtype,
                    kind_value=m_kind,
                    kind_name=m_kname,
                    kind_selector_node=m_ks_node,
                    kind_selector_token=m_ks_tok,
                    char_len_value=m_clen,
                    char_len_name=m_clen_name,
                    char_len_inquiry=m_clen_inq,
                    char_len_expr_node=m_clen_expr_node,
                    char_len_assumed=m_clen_assumed,
                    dim_specs=m_dims,
                    initializer_node=init_nid,
                    is_pointer=source_scalar_bool(mnode, "is_pointer", False),
                    is_allocatable=source_scalar_bool(mnode, "is_allocatable", False),
                    is_polymorphic=source_scalar_bool(mnode, "is_polymorphic", False),
                    nopass=source_scalar_bool(mnode, "nopass", False),
                    pass_arg=m_pass_arg,
                    char_len_deferred=m_clen_deferred,
                    is_procedure=m_is_proc,
                    procedure_interface=m_proc_iface,
                    origin=mnode.origin,
                )
            )
        elif isinstance(item, SourceSequenceValue):
            for sub in item.items:
                _visit_members(sub)
        elif isinstance(item, SourceChoice):
            for alt in item.alternatives:
                for sub in alt.items:
                    _visit_members(sub)

    for mem_item in source_field(node, "members"):
        _visit_members(mem_item)

    bindings: list[CollectedTypeBindingRecord] = []
    guarded_finals: list[tuple[str, GuardID, OriginID]] = []
    empty_tbp_records: list[tuple[GuardID, OriginID]] = []

    def _visit_bindings(item: object) -> None:
        if isinstance(item, SourceChild):
            if not builder.has_source_node(item.node_id):
                return
            bnode = builder.source_node(item.node_id)
            btag = bnode.node_id.structural_path[1] if len(bnode.node_id.structural_path) > 1 else ""
            if btag != "TypeBoundProcedure":
                return
            if source_scalar_bool(bnode, "is_final", False):
                ftarget = source_scalar_str(bnode, "target").strip().lower()
                if ftarget:
                    guarded_finals.append((ftarget, builder.node_guard(bnode.node_id), bnode.origin))
                return
            bname = source_scalar_str(bnode, "name").strip().lower()
            if not bname:
                empty_tbp_records.append((builder.node_guard(bnode.node_id), bnode.origin))
                return
            btarget = source_scalar_str(bnode, "target").strip().lower() or bname
            gens = tuple(_extract_str_list(bnode, "generics"))
            if gens:
                btarget = source_scalar_str(bnode, "target").strip().lower()
            raw_pass = source_scalar_str(bnode, "pass_arg").strip().lower()
            raw_iface = source_scalar_str(bnode, "iface").strip().lower()
            if not raw_pass and raw_iface:
                btoks = [t.lower() for t in _event_tokens_for_span(builder, bnode.origin)]
                has_pass_arg = any(
                    btoks[i] == "pass" and i + 3 < len(btoks)
                    and btoks[i + 1] == "(" and btoks[i + 2] == raw_iface and btoks[i + 3] == ")"
                    for i in range(len(btoks))
                )
                has_proc_iface = any(
                    btoks[i] == "procedure" and i + 3 < len(btoks)
                    and btoks[i + 1] == "(" and btoks[i + 2] == raw_iface and btoks[i + 3] == ")"
                    for i in range(len(btoks))
                )
                if has_pass_arg and not has_proc_iface:
                    raw_pass = raw_iface
                    raw_iface = ""
            btoks_bind = [t.lower() for t in _event_tokens_for_span(builder, bnode.origin)]
            dcolon_idx = -1
            if "::" in btoks_bind:
                dcolon_idx = btoks_bind.index("::") + 1
            else:
                for ti in range(len(btoks_bind) - 1):
                    if btoks_bind[ti] == ":" and btoks_bind[ti + 1] == ":":
                        dcolon_idx = ti + 2
                        break
            if (
                not gens
                and dcolon_idx >= 0
                and btoks_bind[0] != "generic"
                and "=>" not in btoks_bind
                and "," in btoks_bind[dcolon_idx:]
            ):
                multi_names = [
                    tok for tok in btoks_bind[dcolon_idx:]
                    if tok != "," and tok.isidentifier()
                ]
                if len(multi_names) > 1:
                    for mn in multi_names:
                        bindings.append(
                            CollectedTypeBindingRecord(
                                name=mn,
                                target=mn,
                                nopass=source_scalar_bool(bnode, "nopass", False),
                                pass_arg=raw_pass,
                                generics=gens,
                                deferred=source_scalar_bool(bnode, "deferred", False),
                                non_overridable=source_scalar_bool(bnode, "non_overridable", False),
                                iface=raw_iface,
                                guard=builder.node_guard(bnode.node_id),
                                origin=bnode.origin,
                            )
                        )
                    return
            bindings.append(
                CollectedTypeBindingRecord(
                    name=bname,
                    target=btarget,
                    nopass=source_scalar_bool(bnode, "nopass", False),
                    pass_arg=raw_pass,
                    generics=gens,
                    deferred=source_scalar_bool(bnode, "deferred", False),
                    non_overridable=source_scalar_bool(bnode, "non_overridable", False),
                    iface=raw_iface,
                    guard=builder.node_guard(bnode.node_id),
                    origin=bnode.origin,
                )
            )
        elif isinstance(item, SourceSequenceValue):
            for sub in item.items:
                _visit_bindings(sub)
        elif isinstance(item, SourceChoice):
            for alt in item.alternatives:
                for sub in alt.items:
                    _visit_bindings(sub)

    for bind_item in source_field(node, "bindings"):
        _visit_bindings(bind_item)

    if empty_tbp_records:
        _starts, _max_ends, _ev_items = _get_file_event_index(builder, node.origin.file_id)
        td_line = node.origin.source_span.start_line
        idx_ev = bisect_right(_starts, td_line - 1)
        in_contains = False
        existing_bkeys = {(b.name, b.target) for b in bindings}
        rec_i = 0
        while idx_ev < len(_ev_items):
            _s_l, _e_l, ev_toks = _ev_items[idx_ev]
            idx_ev += 1
            toks_l = [t.spelling.strip() for t in ev_toks if t.spelling.strip()]
            if not toks_l:
                continue
            lows = [t.lower() for t in toks_l]
            if lows[0] == "end" and (len(lows) == 1 or lows[1] == "type"):
                break
            if lows == ["contains"]:
                in_contains = True
                continue
            if not in_contains or lows[0] != "procedure":
                continue
            # Parse bare "procedure name" or attribute-decorated type-bound procedure line
            g_b, o_b = empty_tbp_records[min(rec_i, len(empty_tbp_records) - 1)]
            rec_i += 1
            is_nopass = "nopass" in lows
            is_def = "deferred" in lows
            is_nonov = "non_overridable" in lows
            p_arg = ""
            i_name = ""
            for ti in range(len(lows) - 3):
                if lows[ti] == "pass" and lows[ti + 1] == "(" and lows[ti + 3] == ")":
                    p_arg = lows[ti + 2]
                elif lows[ti] == "procedure" and lows[ti + 1] == "(" and lows[ti + 3] == ")":
                    i_name = lows[ti + 2]
            if "::" in lows:
                post = lows[lows.index("::") + 1:]
                if "=>" in post:
                    arr_i = post.index("=>")
                    bn = post[arr_i - 1]
                    bt = post[arr_i + 1] if arr_i + 1 < len(post) else bn
                    pairs = [(bn, bt)]
                else:
                    pairs = [(tok, tok) for tok in post if tok != "," and tok.isidentifier()]
            elif "=>" not in lows and len(lows) >= 2:
                start_i = 1
                if lows[1] == "(":
                    close_i = lows.index(")", 2) if ")" in lows[2:] else -1
                    if close_i >= 0:
                        start_i = close_i + 1
                pairs = [(tok, tok) for tok in lows[start_i:] if tok != "," and tok.isidentifier()]
            elif len(lows) >= 2 and lows[1].isidentifier():
                pairs = [(lows[1], lows[1])]
            else:
                pairs = []
            for bn, bt in pairs:
                if (bn, bt) in existing_bkeys:
                    continue
                existing_bkeys.add((bn, bt))
                bindings.append(
                    CollectedTypeBindingRecord(
                        name=bn,
                        target=bt,
                        nopass=is_nopass,
                        pass_arg=p_arg,
                        generics=(),
                        deferred=is_def,
                        non_overridable=is_nonov,
                        iface=i_name,
                        guard=g_b,
                        origin=o_b,
                    )
                )

    finals = tuple(_extract_str_list(node, "finals"))

    builder.add_derived_type(
        CollectedDerivedTypeRecord(
            type_id=type_id,
            entity_id=type_eid,
            scope_id=scope_id,
            name=tname,
            raw_name=raw_tname,
            node_id=node.node_id,
            guard=tguard,
            is_sequence=source_scalar_bool(node, "is_sequence", False),
            extends_name=source_scalar_str(node, "extends").strip().lower(),
            access=access,
            members=tuple(members),
            origin=node.origin,
            bindings=tuple(bindings),
            finals=finals,
            guarded_finals=tuple(guarded_finals),
        )
    )


def _unsupported_family_for_type(var_type: str) -> str:
    if var_type in {"TYPE", "CLASS", "DERIVED"}:
        return "R4"
    return "R3"


def _unsupported_family_for_attr(attr: str) -> str:
    if attr in {"DIMENSION", "ALLOCATABLE", "POINTER", "TARGET", "CONTIGUOUS"}:
        return "R3"
    if attr in {"INTENT", "OPTIONAL", "VALUE", "EXTERNAL", "INTRINSIC"}:
        return "R5"
    if attr in {"PUBLIC", "PRIVATE"}:
        return "R6"
    return "R3"


def _validate_decl_dims(
    builder: SemanticBuilder,
    dim_specs: tuple[SourceDimSpec, ...],
    err_node_id: NodeID,
    raw_name: str,
    dc: DiagnosticCollector,
    *,
    is_dummy: bool = False,
    is_parameter: bool = False,
    is_cray_pointee: bool = False,
) -> bool:
    if not dim_specs:
        return True
    if len(dim_specs) > 7:
        err = builder.mark_unsupported(
            CellKey(err_node_id, "R3", "shape"),
            "R3",
            f"array rank {len(dim_specs)} > 7 is not supported in M6.a: '{raw_name}'",
            err_node_id,
        ).error
        dc.error("E_UNSUP", str(err))
        return False
    for idx, spec in enumerate(dim_specs):
        if spec.form_hint == "deferred":
            continue
        if is_dummy:
            if spec.form_hint in ("explicit", "assumed_shape", "deferred"):
                continue
            if spec.form_hint == "assumed_rank" and len(dim_specs) == 1:
                continue
            if spec.form_hint == "assumed_size" and idx == len(dim_specs) - 1:
                continue
        elif is_cray_pointee and spec.form_hint == "assumed_size" and idx == len(dim_specs) - 1:
            continue
        elif is_parameter and spec.form_hint == "assumed_size":
            continue
        elif spec.form_hint == "explicit":
            continue
        err = builder.mark_unsupported(
            CellKey(err_node_id, "R3", "shape"),
            "R3",
            f"non-explicit ({spec.form_hint}) array shape is not supported for '{raw_name}'",
            err_node_id,
        ).error
        dc.error("E_UNSUP", str(err))
        return False
    return True


def _resolve_decl_dimensions(
    builder: SemanticBuilder,
    var_node: SourceNode,
    decl_node: SourceNode | None,
) -> tuple[SourceDimSpec, ...]:
    """Decode array dimensions and recover assumed-rank `a(..)` from SourceTextEvents."""
    dim_specs = source_decl_dimensions(var_node, decl_node)
    if (
        len(dim_specs) == 2
        and all(
            d.form_hint == "deferred" and d.lower_node is None and d.upper_node is None
            for d in dim_specs
        )
    ):
        fid = var_node.origin.file_id
        lo_line = min(
            var_node.origin.source_span.start_line,
            decl_node.origin.source_span.start_line if decl_node is not None else var_node.origin.source_span.start_line,
        )
        hi_line = max(
            var_node.origin.source_span.end_line,
            decl_node.origin.source_span.end_line if decl_node is not None else var_node.origin.source_span.end_line,
        )
        raw_name = source_scalar_str(var_node, "name").strip().lower()
        starts, max_ends, items = _get_file_event_index(builder, fid)
        if items:
            lo = bisect_left(max_ends, lo_line)
            hi = bisect_right(starts, hi_line)
            for sp_s, sp_e, ev_tokens in items[lo:hi]:
                if sp_e < lo_line or sp_s > hi_line:
                    continue
                toks = [
                    tok.spelling.strip()
                    for tok in ev_tokens
                    if tok.spelling.strip()
                ]
                if raw_name:
                    for i, tk in enumerate(toks):
                        if tk.lower() == raw_name and i + 1 < len(toks) and toks[i + 1] == "(":
                            j = i + 2
                            while j < len(toks) and toks[j] != ")":
                                if toks[j] == ".." or (
                                    toks[j] == "." and j + 1 < len(toks) and toks[j + 1] == "."
                                ):
                                    return (SourceDimSpec(form_hint="assumed_rank"),)
                                j += 1
                for k, tk in enumerate(toks):
                    if tk.lower() == "dimension" and k + 1 < len(toks) and toks[k + 1] == "(":
                        j = k + 2
                        while j < len(toks) and toks[j] != ")":
                            if toks[j] == ".." or (
                                toks[j] == "." and j + 1 < len(toks) and toks[j + 1] == "."
                            ):
                                return (SourceDimSpec(form_hint="assumed_rank"),)
                            j += 1
                    if tk == ".." or (tk == "." and k + 1 < len(toks) and toks[k + 1] == "."):
                        if not raw_name:
                            return (SourceDimSpec(form_hint="assumed_rank"),)
    return dim_specs


_LINE_TOKENS_CACHE: dict[
    tuple[int, Any],
    dict[FileID, tuple[list[int], dict[int, list[Any]]]],
] = {}

_STRIPPED_LINE_TOKENS_CACHE: dict[
    tuple[int, Any],
    dict[tuple[FileID, int], list[tuple[int, int, str]]],
] = {}


def _get_stripped_line_tokens(
    builder: SemanticBuilder,
    fid: FileID,
    line_no: int,
) -> list[tuple[int, int, str]]:
    key = (id(builder), builder.compilation_id)
    scache = _STRIPPED_LINE_TOKENS_CACHE.get(key)
    if scache is None:
        if len(_STRIPPED_LINE_TOKENS_CACHE) >= 8:
            _STRIPPED_LINE_TOKENS_CACHE.clear()
        scache = {}
        _STRIPPED_LINE_TOKENS_CACHE[key] = scache
    lkey = (fid, line_no)
    cached = scache.get(lkey)
    if cached is None:
        _sorted_l, lmap = _get_file_line_tokens(builder, fid)
        cached = [
            (tok.origin.source_span.start_column, tok.origin.source_span.end_column, tok.spelling.strip())
            for tok in lmap.get(line_no, ())
        ]
        scache[lkey] = cached
    return cached


def _get_file_line_tokens(
    builder: SemanticBuilder,
    fid: FileID,
) -> tuple[list[int], dict[int, list[Any]]]:
    key = (id(builder), builder.compilation_id)
    by_fid = _LINE_TOKENS_CACHE.get(key)
    if by_fid is None:
        if len(_LINE_TOKENS_CACHE) >= 8:
            _LINE_TOKENS_CACHE.clear()
        raw_by_fid: dict[FileID, dict[int, list[Any]]] = {}
        for sp in builder.source_programs():
            for sf in sp.files:
                lmap = raw_by_fid.setdefault(sf.file_id, {})
                for ev in sf.events:
                    tev = ev if isinstance(ev, SourceTextEvent) else getattr(ev, "payload", None)
                    if not isinstance(tev, SourceTextEvent):
                        continue
                    for tok in tev.tokens:
                        lmap.setdefault(tok.origin.source_span.start_line, []).append(tok)
        by_fid = {f_k: (sorted(lmap), lmap) for f_k, lmap in raw_by_fid.items()}
        _LINE_TOKENS_CACHE[key] = by_fid
    return by_fid.get(fid, ([], {}))


_EVENT_INDEX_CACHE: dict[
    tuple[int, Any],
    dict[FileID, tuple[list[int], list[int], list[tuple[int, int, tuple[Any, ...]]]]],
] = {}


def _get_file_event_index(
    builder: SemanticBuilder,
    fid: FileID,
) -> tuple[list[int], list[int], list[tuple[int, int, tuple[Any, ...]]]]:
    key = (id(builder), builder.compilation_id)
    by_fid = _EVENT_INDEX_CACHE.get(key)
    if by_fid is None:
        if len(_EVENT_INDEX_CACHE) >= 8:
            _EVENT_INDEX_CACHE.clear()
        by_fid = {}
        for sp in builder.source_programs():
            for sf in sp.files:
                items: list[tuple[int, int, tuple[Any, ...]]] = []
                for ev in sf.events:
                    tev = ev if isinstance(ev, SourceTextEvent) else getattr(ev, "payload", None)
                    if not isinstance(tev, SourceTextEvent):
                        continue
                    sp_ev = ev.origin.source_span
                    items.append((sp_ev.start_line, sp_ev.end_line, tev.tokens))
                items.sort(key=lambda it: (it[0], it[1]))
                starts = [it[0] for it in items]
                max_ends: list[int] = []
                cur_max = 0
                for _s, e, _toks in items:
                    if e > cur_max:
                        cur_max = e
                    max_ends.append(cur_max)
                by_fid[sf.file_id] = (starts, max_ends, items)
        _EVENT_INDEX_CACHE[key] = by_fid
    return by_fid.get(fid, ([], [], []))


def _event_tokens_for_span(builder: SemanticBuilder, origin: OriginID) -> list[str]:
    fid = origin.file_id
    lo_line = origin.source_span.start_line
    hi_line = origin.source_span.end_line
    starts, max_ends, items = _get_file_event_index(builder, fid)
    if not items:
        return []
    right = bisect_right(starts, hi_line)
    matched: list[tuple[Any, ...]] = []
    idx = right - 1
    while idx >= 0 and max_ends[idx] >= lo_line:
        _s_line, e_line, ev_toks = items[idx]
        if e_line >= lo_line:
            matched.append(ev_toks)
        idx -= 1
    if not matched:
        return []
    matched.reverse()
    toks: list[str] = []
    comment_line: int | None = None
    for ev_toks in matched:
        for tok in ev_toks:
            tline = tok.origin.source_span.start_line
            if comment_line is not None and tline == comment_line:
                continue
            comment_line = None
            s = tok.spelling.strip()
            if not s:
                continue
            if s.startswith("!"):
                comment_line = tline
                continue
            toks.append(s)
    return toks


def _recover_generic_specs_from_tokens(toks: list[str]) -> list[str]:
    specs: list[str] = []
    i = 0
    while i < len(toks):
        ku = toks[i].upper()
        if ku in ("OPERATOR", "ASSIGNMENT") and i + 1 < len(toks) and toks[i + 1] == "(":
            depth = 1
            j = i + 2
            inner: list[str] = []
            while j < len(toks) and depth > 0:
                if toks[j] == "(":
                    depth += 1
                    inner.append(toks[j])
                elif toks[j] == ")":
                    depth -= 1
                    if depth > 0:
                        inner.append(toks[j])
                else:
                    inner.append(toks[j])
                j += 1
            if depth == 0 and inner:
                specs.append(f"{ku.lower()}({''.join(inner).lower()})")
            i = j
        else:
            i += 1
    return specs


def _split_attrs_top_level(raw: str) -> list[str]:
    parts: list[str] = []
    cur: list[str] = []
    depth = 0
    for ch in raw:
        if ch == "(":
            depth += 1
            cur.append(ch)
        elif ch == ")":
            depth = max(0, depth - 1)
            cur.append(ch)
        elif (ch == "," or (ch.isspace() and depth == 0)) and depth == 0:
            if cur:
                parts.append("".join(cur))
                cur.clear()
        else:
            cur.append(ch)
    if cur:
        parts.append("".join(cur))
    return parts


def _extract_attributes(decl_node: SourceNode) -> list[str]:
    out: list[str] = []
    for item in source_field(decl_node, "attributes"):
        if isinstance(item, SourceScalarValue) and isinstance(item.value, str):
            for part in _split_attrs_top_level(item.value):
                tok = "".join(part.split()).upper()
                if tok:
                    out.append(tok)
    return out


def _classify_decl_attrs(attrs: list[str]) -> tuple[str, bool, bool, bool]:
    intent = ""
    is_opt = False
    is_val = False
    conflict = False
    for attr in attrs:
        if attr in ("INTENT(IN)", "INTENT(OUT)", "INTENT(INOUT)"):
            cur = attr[7:-1]
            if intent and intent != cur:
                conflict = True
            intent = cur
        elif attr == "OPTIONAL":
            is_opt = True
        elif attr == "VALUE":
            is_val = True
    return intent, is_opt, is_val, conflict


def _extract_str_list(node: SourceNode, field_name: str) -> tuple[str, ...]:
    out: list[str] = []
    for item in source_field(node, field_name):
        if isinstance(item, SourceSequenceValue):
            for sub in item.items:
                if isinstance(sub, SourceScalarValue) and sub.value is not None:
                    s = str(sub.value).strip().lower()
                    if s:
                        out.append(s)
        elif isinstance(item, SourceScalarValue) and item.value is not None:
            s = str(item.value).strip().lower()
            if s:
                out.append(s)
    return tuple(out)


def _extract_rename_pairs(node: SourceNode) -> tuple[tuple[str, str], ...]:
    pairs: list[tuple[str, str]] = []
    for item in source_field(node, "rename_pairs"):
        if isinstance(item, SourceSequenceValue) and len(item.items) >= 2:
            a, b = item.items[0], item.items[1]
            if isinstance(a, SourceScalarValue) and isinstance(b, SourceScalarValue):
                pairs.append((str(a.value).strip().lower(), str(b.value).strip().lower()))
        elif isinstance(item, SourceScalarValue) and item.value is not None:
            s = str(item.value).strip().lower()
            pairs.append((s, s))
    return tuple(pairs)


def _collect_interface_block(
    builder: SemanticBuilder,
    node: SourceNode,
    target_scope: ScopeID,
    interface_start_line: int | None = None,
) -> None:
    """Extract CollectedInterfaceRecord (and nested blocks) from an InterfaceBlock node."""
    def _mapping_entries(val: object) -> dict[str, object]:
        if isinstance(val, SourceMappingValue):
            return {e.key.lower(): e.value for e in val.entries}
        return {}

    def _scalar(val: object, default: str = "") -> str:
        if isinstance(val, SourceScalarValue) and val.value is not None:
            return str(val.value)
        return default

    gname = source_scalar_str(node, "name").strip().lower()
    procs = _extract_str_list(node, "procedures")
    mod_procs = _extract_str_list(node, "module_procedures")
    mod_proc_set = set(mod_procs)
    guard = builder.node_guard(node.node_id)

    bind_c_names = _mapping_entries(source_single_field(node, "bind_c_names"))
    ret_types = _mapping_entries(source_single_field(node, "proc_return_types"))
    res_names = _mapping_entries(source_single_field(node, "proc_result_names"))
    param_types_map = _mapping_entries(source_single_field(node, "proc_param_types"))
    param_ranks_map = _mapping_entries(source_single_field(node, "proc_param_ranks"))
    param_lens_map = _mapping_entries(source_single_field(node, "proc_param_lengths"))
    param_dims_map = _mapping_entries(source_single_field(node, "proc_param_dims"))
    bind_c_params_map = _mapping_entries(source_single_field(node, "bind_c_params"))
    bind_c_res_map = _mapping_entries(source_single_field(node, "bind_c_result"))
    proc_params_map = _mapping_entries(source_single_field(node, "proc_params"))
    tok_procs = extract_interface_procs_from_source(
        builder, node, guard, start_line=interface_start_line
    )

    seen_procs: list[str] = []
    for p in (*procs, *mod_procs):
        if p not in seen_procs:
            seen_procs.append(p)

    entries: list[CollectedInterfaceProcedure] = []
    for pname in seen_procs:
        tp = tok_procs.get(pname, {})
        ptypes = {k: _scalar(v).upper() for k, v in _mapping_entries(param_types_map.get(pname)).items()}
        tp_types = tp.get("param_types")
        if isinstance(tp_types, dict):
            for k, v in tp_types.items():
                if v:
                    ptypes[k] = v
        pranks: dict[str, int] = {}
        for k, v in _mapping_entries(param_ranks_map.get(pname)).items():
            if isinstance(v, SourceScalarValue) and isinstance(v.value, int):
                pranks[k] = v.value
        plens: dict[str, int] = {}
        for k, v in _mapping_entries(param_lens_map.get(pname)).items():
            if isinstance(v, SourceScalarValue) and isinstance(v.value, int):
                plens[k] = v.value
        tp_lens = tp.get("param_lengths")
        if isinstance(tp_lens, dict):
            for k, v in tp_lens.items():
                if isinstance(v, int) and v != 0 and k not in plens:
                    plens[k] = v
        pdims: dict[str, tuple[str, ...]] = {}
        for k, v in _mapping_entries(param_dims_map.get(pname)).items():
            if isinstance(v, SourceSequenceValue):
                pdims[k] = tuple(
                    "".join(_scalar(tok) for tok in sub.items)
                    if isinstance(sub, SourceSequenceValue)
                    else _scalar(sub)
                    for sub in v.items
                )
        tp_dims = tp.get("param_dims")
        if isinstance(tp_dims, dict):
            for k, v in tp_dims.items():
                if v and k not in pdims:
                    pdims[k] = tuple(str(x) for x in v)
        pattrs: dict[str, tuple[str, ...]] = {}
        pnames: list[str] = []
        raw_pp = proc_params_map.get(pname)
        if isinstance(raw_pp, SourceSequenceValue):
            for pair in raw_pp.items:
                if isinstance(pair, SourceSequenceValue) and len(pair.items) >= 2:
                    dn = _scalar(pair.items[0]).strip().lower()
                    if not dn:
                        continue
                    pnames.append(dn)
                    attr_seq = pair.items[1]
                    if isinstance(attr_seq, SourceSequenceValue):
                        pattrs[dn] = tuple(_scalar(a).upper() for a in attr_seq.items if _scalar(a))
        raw_tp_pnames = tp.get("param_names")
        if not pnames and isinstance(raw_tp_pnames, tuple):
            pnames = [str(dn) for dn in raw_tp_pnames]
        tp_attrs = tp.get("param_attrs")
        if isinstance(tp_attrs, dict):
            for dn_k, extra_a in tp_attrs.items():
                cur_a = list(pattrs.get(dn_k, ()))
                for a in extra_a:
                    if a not in cur_a:
                        cur_a.append(a)
                if cur_a:
                    pattrs[dn_k] = tuple(cur_a)
        bc_params: list[tuple[str, str, bool]] = []
        raw_bcp = bind_c_params_map.get(pname)
        if isinstance(raw_bcp, SourceSequenceValue):
            for tup in raw_bcp.items:
                if isinstance(tup, SourceSequenceValue) and len(tup.items) >= 3:
                    dn = _scalar(tup.items[0]).strip().lower()
                    ct = _scalar(tup.items[1])
                    iv = bool(isinstance(tup.items[2], SourceScalarValue) and tup.items[2].value)
                    bc_params.append((dn, ct, iv))
        raw_ret = _scalar(ret_types.get(pname)).upper()
        if tp.get("return_type") and (not raw_ret or "(" not in raw_ret):
            raw_ret = str(tp["return_type"]).upper()
        raw_bcn = _scalar(bind_c_names.get(pname))
        is_bc = bool(raw_bcn) or bool(tp.get("is_bind_c"))
        if not raw_bcn and is_bc and tp.get("bind_c_name") is not None:
            raw_bcn = str(tp["bind_c_name"])
        res_name_d = (_scalar(res_names.get(pname)).strip().lower() or str(tp.get("result_name") or pname).lower())
        raw_rdims = tp.get("result_dims") or pdims.get(res_name_d, ())
        rdims_t = tuple(str(x) for x in raw_rdims) if isinstance(raw_rdims, (tuple, list)) else ()
        raw_rattrs = tp.get("result_attrs")
        rattrs_t = tuple(str(x) for x in raw_rattrs) if isinstance(raw_rattrs, tuple) else ()
        raw_rlen = tp.get("return_length")
        rlen_t = raw_rlen if isinstance(raw_rlen, int) and not isinstance(raw_rlen, bool) else 0
        entries.append(
            CollectedInterfaceProcedure(
                scope_id=target_scope,
                node_id=node.node_id,
                proc_name=pname,
                is_module_procedure=pname in mod_proc_set or bool(tp.get("is_module_procedure")),
                bind_c_name=raw_bcn,
                return_type=raw_ret,
                result_name=_scalar(res_names.get(pname)).strip().lower() or str(tp.get("result_name") or ""),
                param_names=tuple(pnames),
                param_types=ptypes,
                param_ranks=pranks,
                param_lengths=plens,
                param_dims=pdims,
                param_attrs=pattrs,
                bind_c_params=tuple(bc_params),
                bind_c_result=_scalar(bind_c_res_map.get(pname)),
                guard=guard,
                is_bind_c=is_bc,
                result_dims=rdims_t,
                result_attrs=rattrs_t,
                is_elemental=bool(tp.get("is_elemental")),
                return_length=rlen_t,
                result_char_len_expr=str(tp.get("result_char_len_expr") or ""),
            )
        )

    builder.add_interface_record(
        CollectedInterfaceRecord(
            scope_id=target_scope,
            node_id=node.node_id,
            generic_name=gname,
            procedures=procs,
            module_procedures=mod_procs,
            entries=tuple(entries),
            guard=guard,
            origin=node.origin,
        )
    )
    eff_iface_line = (
        interface_start_line
        if interface_start_line is not None
        else node.origin.source_span.start_line
    )

    def _walk_nested(item: object, in_choice: bool) -> None:
        if isinstance(item, SourceChild):
            if builder.has_source_node(item.node_id):
                _collect_interface_block(
                    builder,
                    builder.source_node(item.node_id),
                    target_scope,
                    interface_start_line=(eff_iface_line if in_choice else None),
                )
        elif isinstance(item, SourceChoice):
            for alt in item.alternatives:
                for sub in alt.items:
                    _walk_nested(sub, True)
        elif isinstance(item, SourceSequenceValue):
            for seq_sub in item.items:
                _walk_nested(seq_sub, in_choice)

    for nested_item in source_field(node, "nested"):
        _walk_nested(nested_item, False)


def _iter_block_body_node_ids(builder: SemanticBuilder, block_node: SourceNode) -> list[NodeID]:
    out: list[NodeID] = []
    seen_ids: set[NodeID] = set()

    def walk(item: object) -> None:
        if isinstance(item, SourceChild):
            if item.node_id not in seen_ids:
                seen_ids.add(item.node_id)
                out.append(item.node_id)
        elif isinstance(item, SourceChoice):
            for alt in item.alternatives:
                for sub in alt.items:
                    walk(sub)
        elif isinstance(item, SourceUnitBodySyntax):
            for bi in item.source_order:
                walk(bi.child)
        elif isinstance(item, SourceSequenceValue):
            for seq_item in item.items:
                walk(seq_item)

    unit_body_items = source_field(block_node, "unit_body")
    body_items = unit_body_items if unit_body_items else source_field(block_node, "body")
    for item in body_items:
        walk(item)
    return out


class DeclarationCollectPass(Pass):
    """Collect IMPLICIT NONE, scalar declarations, and PARAMETER declarations."""

    name = "declaration-collect"
    description = "Collect explicit declarations from M2 PROGRAM units"
    input_type = dict
    output_type = dict
    requires = {"semantic_builder", "scopes_collected"}
    produces = {"declarations_collected"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        builder: SemanticBuilder | None = ctx.semantic_builder
        if builder is None:
            dc.error("E060", "declaration-collect missing semantic_builder")
            return PassResult.failure(dc, partial_output=input_data)

        entity_counter: dict[tuple[object, str], tuple[EntityID, str]] = {}

        # Per-file build macro environment for dead-branch COMMON pruning.
        file_flag_ids = getattr(ctx, "source_file_flag_ids", None) or {}
        file_path_map = dict(builder.file_paths())
        file_defined_macros_map: dict[FileID, set[str]] = {}
        for sp_prog in builder.source_programs():
            for sf in sp_prog.files:
                defs = file_defined_macros_map.setdefault(sf.file_id, set())
                for ev in sf.events:
                    if isinstance(ev.payload, (SourceMacroDefineEvent, SourceMacroUndefEvent)):
                        defs.add(ev.payload.name)
        file_active_macros_cache: dict[FileID, tuple[dict[str, str | None], frozenset[str]]] = {}

        def _build_macros_for_file(fid: FileID) -> tuple[dict[str, str | None], frozenset[str]]:
            cached = file_active_macros_cache.get(fid)
            if cached is not None:
                return cached
            ff = flags_for_file(ctx, file_flag_ids.get(fid, ""), file_path_map.get(fid, ""))
            comp = (ff.compiler or getattr(ctx, "compiler", "gfortran") or "gfortran").lower()
            if "ifort" in comp or "ifx" in comp:
                active: dict[str, str | None] = {"F2C_COMPILER_IFORT": "1", "__INTEL_COMPILER": "1"}
            else:
                active = {"F2C_COMPILER_GFORTRAN": "1", "__GFORTRAN__": "1"}
            for d_flag in ff.defines:
                if d_flag.startswith("-D"):
                    body = d_flag[2:]
                    if "=" in body:
                        mname, mval = body.split("=", 1)
                        active[mname.strip()] = mval.strip()
                    else:
                        active[body.strip()] = None
                elif d_flag.startswith("-U"):
                    active.pop(d_flag[2:].strip(), None)
            res_m = (active, frozenset(file_defined_macros_map.get(fid, ())))
            file_active_macros_cache[fid] = res_m
            return res_m

        all_units_dc = builder.units()
        contained_names_by_parent: dict[ScopeID | None, set[str]] = {}
        mod_scope_by_name_sf: dict[str, ScopeID] = {}
        for _u_dc in all_units_dc:
            contained_names_by_parent.setdefault(_u_dc.parent_scope, set()).add(_u_dc.name)
            if _u_dc.unit_kind == "Module":
                mod_scope_by_name_sf[_u_dc.name] = _u_dc.unit_scope

        for unit in all_units_dc:
            unit_node = builder.source_node(unit.unit_node_id)
            dummy_set = frozenset(unit.dummy_names) | frozenset(
                dn for e in unit.entries for dn in e.dummy_names
            )
            cray_pointee_names: set[str] = set()
            for _ph_cp, _cid_cp in iter_unit_body_nodes(builder, unit_node):
                _cn_cp = builder.source_node(_cid_cp)
                _tg_cp = _cn_cp.node_id.structural_path[1] if len(_cn_cp.node_id.structural_path) > 1 else ""
                if _tg_cp == "PointerStmt" and _cn_cp.fields:
                    for _it_cp in _cn_cp.fields[0].items:
                        if isinstance(_it_cp, SourceMappingValue):
                            for _e_cp in _it_cp.entries:
                                if _e_cp.key == "pointee" and isinstance(_e_cp.value, SourceScalarValue) and isinstance(_e_cp.value.value, str):
                                    _pn_cp = _e_cp.value.value.strip().lower()
                                    if _pn_cp:
                                        cray_pointee_names.add(_pn_cp)
            cray_pointee_set = frozenset(cray_pointee_names)
            seen_header_char_decl = False
            if unit.unit_kind == "Function" and unit.prefix_return_type:
                norm_pr_type = normalize_derived_type_spelling(unit.prefix_return_type)
                if not _is_supported_decl_type(norm_pr_type):
                    family = _unsupported_family_for_type(unit.prefix_return_type)
                    err = builder.mark_unsupported(
                        CellKey(unit.unit_node_id, family, "return_type"),
                        family,
                        f"function return type '{unit.prefix_return_type}' is not supported",
                        unit.unit_node_id,
                    ).error
                    dc.error("E_UNSUP", str(err))
                else:
                    res_eid = EntityID(
                        kind=EntityKind.DATA,
                        scope=unit.unit_scope,
                        declaration_node=unit.unit_node_id,
                        item_position=0,
                    )
                    entity_counter[(unit.unit_scope, unit.result_name)] = (
                        res_eid,
                        unit.result_name,
                    )
                    builder.set_entity_name(res_eid, unit.result_name)
                    builder.add_decl_arm(
                        CollectedDeclArm(
                            entity_id=res_eid,
                            scope_id=unit.unit_scope,
                            var_name=unit.result_name,
                            guard=builder.node_guard(unit.unit_node_id),
                            var_type=unit.prefix_return_type,
                            kind_value=unit.prefix_return_kind,
                            kind_name=unit.prefix_return_kind_name,
                            kind_selector_node=unit.prefix_return_kind_node,
                            kind_selector_token="",
                            char_len_value=unit.prefix_return_len if unit.prefix_return_len > 0 else 0,
                            char_len_is_assumed=unit.prefix_return_len_is_assumed,
                            char_len_expr_node=unit.prefix_return_len_node,
                            is_parameter=False,
                            initializer_node=None,
                            decl_node_id=unit.unit_node_id,
                            origin=unit_node.origin,
                            is_from_function_header=True,
                        )
                    )
            def _collect_node_decl(child_id: NodeID, target_scope: ScopeID) -> None:
                nonlocal seen_header_char_decl
                child = builder.source_node(child_id)
                if child.kind is SourceNodeKind.USE_STATEMENT:
                    builder.add_use_record(
                        CollectedUseRecord(
                            scope_id=target_scope,
                            node_id=child_id,
                            module_name=source_scalar_str(child, "module_name").strip().lower(),
                            module_nature=source_scalar_str(child, "module_nature").strip().upper(),
                            only_flag=source_scalar_bool(child, "only_flag", False),
                            rename_pairs=_extract_rename_pairs(child),
                            guard=builder.node_guard(child_id),
                        )
                    )
                    return
                tag = child.node_id.structural_path[1] if len(child.node_id.structural_path) > 1 else ""
                if tag in ("TypeDeclaration", "StructureDeclaration"):
                    _collect_derived_type(builder, child, target_scope, dc)
                    return
                if child.kind is SourceNodeKind.INTERFACE_BLOCK or tag == "InterfaceBlock":
                    _collect_interface_block(builder, child, target_scope)
                    return
                if tag == "Format":
                    fmt_lbl = source_scalar_int(child, "label", 0)
                    fmt_str = source_scalar_str(child, "format_string")
                    if fmt_lbl > 0:
                        fmt_fid = child.origin.file_id
                        fmt_sline = child.origin.source_span.start_line
                        def _is_q(s: str) -> bool:
                            return len(s) >= 2 and s[0] in ("'", '"') and s[-1] == s[0]
                        sorted_fmt_lines, fmt_line_toks = _get_file_line_tokens(builder, fmt_fid)
                        raw_paren_toks: list[str] = []
                        in_fmt_paren = False
                        paren_depth = 0
                        start_idx_f = bisect_left(sorted_fmt_lines, fmt_sline)
                        for ln_p in sorted_fmt_lines[start_idx_f:]:
                            ltoks_p = [
                                t_p for t_p in fmt_line_toks[ln_p]
                                if t_p.spelling.strip() and not t_p.spelling.strip().startswith("!")
                            ]
                            if not ltoks_p:
                                continue
                            if ln_p > fmt_sline:
                                t0 = ltoks_p[0]
                                if t0.spelling.strip() == "&" or (
                                    len(t0.spelling.strip()) == 1 and t0.origin.source_span.start_column == 6
                                ):
                                    ltoks_p = ltoks_p[1:]
                            if ltoks_p and ltoks_p[-1].spelling.strip() == "&":
                                ltoks_p = ltoks_p[:-1]
                            for t_p in ltoks_p:
                                ts_p = t_p.spelling.strip()
                                if not in_fmt_paren:
                                    if ts_p == "(":
                                        in_fmt_paren = True
                                        paren_depth = 1
                                        raw_paren_toks.append(ts_p)
                                else:
                                    raw_paren_toks.append(ts_p)
                                    if ts_p == "(":
                                        paren_depth += 1
                                    elif ts_p == ")":
                                        paren_depth -= 1
                                        if paren_depth == 0:
                                            break
                            if in_fmt_paren and paren_depth == 0:
                                break
                        if raw_paren_toks and any(
                            _is_q(raw_paren_toks[idx_f]) and _is_q(raw_paren_toks[idx_f + 1])
                            for idx_f in range(len(raw_paren_toks) - 1)
                        ):
                            rebuilt_parts: list[str] = []
                            for idx_f, tok_f in enumerate(raw_paren_toks):
                                if idx_f > 0 and _is_q(raw_paren_toks[idx_f - 1]) and _is_q(tok_f):
                                    rebuilt_parts.append(" ")
                                elif (
                                    idx_f > 0
                                    and raw_paren_toks[idx_f - 1][-1].isalnum()
                                    and tok_f[0].isalnum()
                                ):
                                    rebuilt_parts.append(" ")
                                rebuilt_parts.append(tok_f)
                            fmt_str = "".join(rebuilt_parts)
                        builder.add_format_record(
                            CollectedFormatRecord(
                                scope_id=target_scope,
                                node_id=child_id,
                                label=fmt_lbl,
                                format_string=fmt_str,
                                guard=builder.node_guard(child_id),
                                origin=child.origin,
                            )
                        )
                    return
                if tag == "DataStmt":
                    if is_assignment_shaped_data_stmt(child):
                        return
                    builder.add_data_stmt_record(
                        CollectedDataStmtRecord(
                            scope_id=target_scope,
                            node_id=child_id,
                            guard=builder.node_guard(child_id),
                            origin=child.origin,
                        )
                    )
                    return
                if tag == "Equivalence":
                    eq_guard = builder.node_guard(child_id)
                    for g_ord, grp in enumerate(source_field(child, "groups")):
                        if not isinstance(grp, SourceSequenceValue):
                            continue
                        eq_items: list[CollectedEquivalenceItem] = []
                        for item in grp.items:
                            if not isinstance(item, SourceMappingValue):
                                continue
                            entries = {e.key: e.value for e in item.entries}
                            name_v = entries.get("name")
                            if not isinstance(name_v, SourceScalarValue) or not isinstance(name_v.value, str):
                                continue
                            vname = name_v.value.strip().lower()
                            if not vname:
                                continue
                            idx_vals: list[int | NodeID] = []
                            idx_v = entries.get("indices")
                            if isinstance(idx_v, SourceSequenceValue):
                                for sub in idx_v.items:
                                    if isinstance(sub, SourceScalarValue) and isinstance(sub.value, int):
                                        idx_vals.append(int(sub.value))
                                    elif isinstance(sub, SourceChild):
                                        idx_vals.append(sub.node_id)
                            sub_s: int | NodeID | None = None
                            sub_e: int | NodeID | None = None
                            ss_v = entries.get("substr_start")
                            if isinstance(ss_v, SourceScalarValue) and isinstance(ss_v.value, int):
                                sub_s = int(ss_v.value)
                            elif isinstance(ss_v, SourceChild):
                                sub_s = ss_v.node_id
                            se_v = entries.get("substr_end")
                            if isinstance(se_v, SourceScalarValue) and isinstance(se_v.value, int):
                                sub_e = int(se_v.value)
                            elif isinstance(se_v, SourceChild):
                                sub_e = se_v.node_id
                            eq_items.append(
                                CollectedEquivalenceItem(
                                    var_name=vname,
                                    index_values=tuple(idx_vals),
                                    substr_start=sub_s,
                                    substr_end=sub_e,
                                )
                            )
                        if len(eq_items) >= 2:
                            builder.add_equivalence_group(
                                CollectedEquivalenceGroupRecord(
                                    scope_id=target_scope,
                                    node_id=child_id,
                                    group_ordinal=g_ord,
                                    items=tuple(eq_items),
                                    guard=eq_guard,
                                    origin=child.origin,
                                )
                            )
                    return
                if tag == "PointerStmt":
                    ptr_guard = builder.node_guard(child_id)
                    for pos, item in enumerate(child.fields[0].items if child.fields else ()):
                        if not isinstance(item, SourceMappingValue):
                            continue
                        entries = {e.key: e.value for e in item.entries}
                        ptr_v = entries.get("pointer")
                        ptee_v = entries.get("pointee")
                        if (
                            not isinstance(ptr_v, SourceScalarValue)
                            or not isinstance(ptr_v.value, str)
                            or not isinstance(ptee_v, SourceScalarValue)
                            or not isinstance(ptee_v.value, str)
                        ):
                            continue
                        raw_ptr = ptr_v.value.strip()
                        raw_ptee = ptee_v.value.strip()
                        ptr_name = raw_ptr.lower()
                        ptee_name = raw_ptee.lower()
                        if not ptr_name or not ptee_name:
                            continue
                        dim_specs_list: list[SourceDimSpec] = []
                        dims_v = entries.get("dims")
                        if isinstance(dims_v, SourceSequenceValue):
                            for d_item in dims_v.items:
                                if isinstance(d_item, SourceSequenceValue):
                                    bounds = d_item.items
                                elif isinstance(d_item, (SourceScalarValue, SourceChild)):
                                    bounds = (d_item,)
                                else:
                                    continue
                                if not bounds:
                                    continue
                                if len(bounds) == 1:
                                    b0 = bounds[0]
                                    if isinstance(b0, SourceScalarValue) and b0.value == "*":
                                        dim_specs_list.append(
                                            SourceDimSpec(lower_scalar=1, upper_scalar="*", form_hint="assumed_size")
                                        )
                                    elif isinstance(b0, SourceScalarValue) and isinstance(b0.value, int):
                                        dim_specs_list.append(
                                            SourceDimSpec(lower_scalar=1, upper_scalar=int(b0.value), form_hint="explicit")
                                        )
                                    elif isinstance(b0, SourceChild):
                                        dim_specs_list.append(
                                            SourceDimSpec(lower_scalar=1, upper_node=b0.node_id, form_hint="explicit")
                                        )
                                elif len(bounds) >= 2:
                                    blo, bhi = bounds[0], bounds[-1]
                                    lo_n = blo.node_id if isinstance(blo, SourceChild) else None
                                    lo_s = blo.value if isinstance(blo, SourceScalarValue) and isinstance(blo.value, (int, str)) else None
                                    hi_n = bhi.node_id if isinstance(bhi, SourceChild) else None
                                    hi_s = bhi.value if isinstance(bhi, SourceScalarValue) and isinstance(bhi.value, (int, str)) else None
                                    f_hint = "assumed_size" if hi_s == "*" else "explicit"
                                    dim_specs_list.append(
                                        SourceDimSpec(
                                            lower_node=lo_n,
                                            upper_node=hi_n,
                                            lower_scalar=lo_s,
                                            upper_scalar=hi_s,
                                            form_hint=f_hint,
                                        )
                                    )
                        dim_specs = tuple(dim_specs_list)
                        builder.add_cray_pointer(
                            CollectedCrayPointerRecord(
                                scope_id=target_scope,
                                node_id=child_id,
                                pointer_name=ptr_name,
                                pointee_name=ptee_name,
                                dim_specs=dim_specs,
                                guard=ptr_guard,
                                origin=child.origin,
                            )
                        )
                        ptr_key = (target_scope, ptr_name)
                        if ptr_key not in entity_counter:
                            ptr_eid = EntityID(
                                kind=EntityKind.DATA,
                                scope=target_scope,
                                declaration_node=child_id,
                                item_position=pos * 2,
                            )
                            entity_counter[ptr_key] = (ptr_eid, raw_ptr)
                            builder.set_entity_name(ptr_eid, raw_ptr)
                            builder.add_decl_arm(
                                CollectedDeclArm(
                                    entity_id=ptr_eid,
                                    scope_id=target_scope,
                                    var_name=ptr_name,
                                    guard=ptr_guard,
                                    var_type="",
                                    kind_value=0,
                                    kind_name="",
                                    kind_selector_node=None,
                                    kind_selector_token="",
                                    is_parameter=False,
                                    initializer_node=None,
                                    decl_node_id=child_id,
                                    origin=child.origin,
                                    is_attr_only=True,
                                )
                            )
                        if dim_specs:
                            key = (target_scope, ptee_name)
                            if key in entity_counter:
                                ptee_eid, _preferred = entity_counter[key]
                            else:
                                ptee_eid = EntityID(
                                    kind=EntityKind.DATA,
                                    scope=target_scope,
                                    declaration_node=child_id,
                                    item_position=pos * 2 + 1,
                                )
                                entity_counter[key] = (ptee_eid, raw_ptee)
                                builder.set_entity_name(ptee_eid, raw_ptee)
                            builder.add_decl_arm(
                                CollectedDeclArm(
                                    entity_id=ptee_eid,
                                    scope_id=target_scope,
                                    var_name=ptee_name,
                                    guard=ptr_guard,
                                    var_type="DIMENSION",
                                    kind_value=0,
                                    kind_name="",
                                    kind_selector_node=None,
                                    kind_selector_token="",
                                    is_parameter=False,
                                    initializer_node=None,
                                    decl_node_id=child_id,
                                    origin=child.origin,
                                    dim_specs=dim_specs,
                                )
                            )
                            builder.associate_node_record(child_id, ptee_eid)
                    return
                if child.kind is not SourceNodeKind.DECLARATION:
                    return
                tag = child.node_id.structural_path[1] if len(child.node_id.structural_path) > 1 else ""
                if tag == "AccessibilityStmt":
                    acc_names = list(_extract_str_list(child, "names"))
                    acc_lower = {n.lower() for n in acc_names}
                    from src.passes.scope_collect import _collect_logical_statements_for_origin
                    acc_stmts = _collect_logical_statements_for_origin(
                        builder,
                        child.origin.file_id,
                        builder.node_guard(child.node_id),
                        child.origin.source_span.start_line,
                        child.origin.source_span.start_line + 12,
                    )
                    acc_toks = acc_stmts[0] if acc_stmts else _event_tokens_for_span(builder, child.origin)
                    for gspec in _recover_generic_specs_from_tokens(acc_toks):
                        if gspec not in acc_lower:
                            acc_names.append(gspec)
                            acc_lower.add(gspec)
                    builder.add_accessibility_record(
                        CollectedAccessibilityRecord(
                            scope_id=target_scope,
                            node_id=child_id,
                            access=source_scalar_str(child, "access").strip().upper(),
                            names=tuple(acc_names),
                            guard=builder.node_guard(child_id),
                        )
                    )
                    return
                if tag == "ImportStmt":
                    builder.add_import_record(
                        CollectedImportRecord(
                            scope_id=target_scope,
                            node_id=child_id,
                            mode=source_scalar_str(child, "mode", "ALL").strip().upper(),
                            names=_extract_str_list(child, "names"),
                            guard=builder.node_guard(child_id),
                        )
                    )
                    return

                var_type = normalize_derived_type_spelling(
                    source_scalar_str(child, "var_type").strip().upper()
                )
                if source_scalar_bool(child, "is_polymorphic", False) and var_type.startswith("TYPE("):
                    var_type = "CLASS(" + var_type[5:]
                decl_guard = builder.node_guard(child_id)

                if var_type == "IMPLICIT":
                    rules = source_single_field(child, "implicit_rules")
                    if isinstance(rules, SourceMappingValue) and not rules.entries:
                        builder.set_implicit_none(target_scope, decl_guard)
                    elif isinstance(rules, SourceMappingValue):
                        for entry in rules.entries:
                            if not isinstance(entry, SourceMappingEntry):
                                continue
                            letter = str(entry.key).strip().lower()
                            val = entry.value
                            if not isinstance(val, SourceSequenceValue) or not val.items:
                                continue
                            items = val.items
                            r_type = (
                                str(items[0].value).strip().upper()
                                if isinstance(items[0], SourceScalarValue)
                                else ""
                            )
                            if r_type not in _SUPPORTED_DECL_TYPES:
                                family = "R3" if r_type in ("TYPE", "CLASS") else "R2"
                                err = builder.mark_unsupported(
                                    CellKey(child_id, family, "implicit_rules"),
                                    family,
                                    f"unsupported IMPLICIT type '{r_type}'",
                                    child_id,
                                ).error
                                dc.error("E_UNSUP", str(err))
                                continue
                            k_or_l = 0
                            if len(items) >= 2 and isinstance(items[1], SourceScalarValue):
                                raw_kl = items[1].value
                                if isinstance(raw_kl, int) and not isinstance(raw_kl, bool):
                                    k_or_l = raw_kl
                            len_name = ""
                            len_inq = False
                            len_expr_node: NodeID | None = None
                            if len(items) >= 3 and isinstance(items[2], SourceMappingValue):
                                for sub_entry in items[2].entries:
                                    if sub_entry.key == "name" and isinstance(sub_entry.value, SourceScalarValue):
                                        len_name = str(sub_entry.value.value).strip().lower()
                                    elif sub_entry.key == "inquiry" and isinstance(sub_entry.value, SourceScalarValue):
                                        len_inq = bool(sub_entry.value.value)
                                    elif sub_entry.key == "expr" and isinstance(sub_entry.value, SourceChild):
                                        len_expr_node = sub_entry.value.node_id
                            if r_type == "CHARACTER" and k_or_l == -1 and not len_name:
                                pass
                            builder.add_implicit_rule(
                                CollectedImplicitRule(
                                    scope_id=target_scope,
                                    letter=letter,
                                    guard=decl_guard,
                                    var_type=r_type,
                                    kind_or_len=k_or_l,
                                    length_name=len_name,
                                    length_inquiry=len_inq,
                                    length_expr_node=len_expr_node,
                                    origin=child.origin,
                                )
                            )
                    else:
                        err = builder.mark_unsupported(
                            CellKey(child_id, "R2", "implicit_rules"),
                            "R2",
                            "unsupported IMPLICIT statement payload",
                            child_id,
                        ).error
                        dc.error("E_UNSUP", str(err))
                    return

                if var_type == "PARAMETER":
                    for pos, var_item in enumerate(source_field(child, "variables")):
                        if not isinstance(var_item, SourceChild):
                            err = builder.mark_unsupported(
                                CellKey(child_id, "R2", f"var_{pos}"),
                                "R2",
                                "split declarator list choice requires normalization before M2 collection",
                                child_id,
                            ).error
                            dc.error("E_UNSUP", str(err))
                            continue
                        var_node = builder.source_node(var_item.node_id)
                        raw_name = source_scalar_str(var_node, "name").strip()
                        var_name = raw_name.lower()
                        if not var_name:
                            continue
                        dim_specs = _resolve_decl_dimensions(builder, var_node, child)
                        if not _validate_decl_dims(
                            builder,
                            dim_specs,
                            var_item.node_id,
                            raw_name,
                            dc,
                            is_dummy=var_name in dummy_set,
                        ):
                            continue
                        param_init_node: NodeID | None = None
                        init_val = source_single_field(var_node, "initial_value")
                        if isinstance(init_val, SourceChild):
                            param_init_node = init_val.node_id
                        if param_init_node is None:
                            err = builder.mark_unsupported(
                                CellKey(var_item.node_id, "R2", "param_init"),
                                "R2",
                                f"PARAMETER '{raw_name}' requires an initializer expression",
                                var_item.node_id,
                            ).error
                            dc.error("E_UNSUP", str(err))
                            continue
                        key = (target_scope, var_name)
                        if key in entity_counter:
                            entity_id, _preferred = entity_counter[key]
                        else:
                            entity_id = EntityID(
                                kind=EntityKind.DATA,
                                scope=target_scope,
                                declaration_node=var_item.node_id,
                                item_position=pos,
                            )
                            entity_counter[key] = (entity_id, raw_name)
                            builder.set_entity_name(entity_id, raw_name)
                        arm = CollectedDeclArm(
                            entity_id=entity_id,
                            scope_id=target_scope,
                            var_name=var_name,
                            guard=builder.guard_arena().and_(
                                decl_guard, builder.node_guard(var_item.node_id)
                            ),
                            var_type="PARAMETER",
                            kind_value=0,
                            kind_name="",
                            kind_selector_node=None,
                            kind_selector_token="",
                            is_parameter=True,
                            initializer_node=param_init_node,
                            decl_node_id=child_id,
                            origin=var_node.origin,
                            dim_specs=dim_specs,
                        )
                        builder.add_decl_arm(arm)
                        builder.associate_node_record(var_item.node_id, entity_id)
                        builder.associate_node_record(child_id, entity_id)
                    return

                attrs = _extract_attributes(child)
                is_proc_decl = var_type == "PROCEDURE"
                proc_iface = ""
                if is_proc_decl:
                    proc_ret_spec = ""
                    for a in attrs:
                        au = a.upper()
                        if au.startswith("PROCEDURE(") and au.endswith(")"):
                            inner_p = a[10:-1].strip()
                            if inner_p:
                                proc_iface = inner_p.lower()
                        elif au.startswith("PROCEDURE_TYPE(") and au.endswith(")"):
                            inner_t = a[15:-1].strip()
                            if inner_t:
                                proc_ret_spec = f"__type__:{inner_t}"
                    if not proc_iface and proc_ret_spec:
                        proc_iface = proc_ret_spec
                is_attr_stmt = (
                    var_type in ("EXTERNAL", "INTRINSIC", "PROCEDURE") or (
                        var_type == "" and bool(attrs) and all(
                            a in (
                                "OPTIONAL", "VALUE", "EXTERNAL", "INTRINSIC",
                                "INTENT(IN)", "INTENT(OUT)", "INTENT(INOUT)",
                                "ALLOCATABLE", "POINTER", "TARGET", "CONTIGUOUS",
                                "SAVE", "VOLATILE", "ASYNCHRONOUS", "PROTECTED",
                            )
                            for a in attrs))
                )
                if is_attr_stmt:
                    if is_proc_decl:
                        bad_proc_attrs = [
                            a for a in attrs
                            if a not in _SUPPORTED_ATTRS
                            and a != "POINTER"
                            and not (a.upper().startswith("PROCEDURE(") and a.endswith(")"))
                            and not (a.upper().startswith("PROCEDURE_TYPE(") and a.endswith(")"))
                        ]
                        if bad_proc_attrs:
                            family = _unsupported_family_for_attr(bad_proc_attrs[0])
                            err = builder.mark_unsupported(
                                CellKey(child_id, family, "attribute"),
                                family,
                                f"declaration attribute '{bad_proc_attrs[0]}' is not supported in M2",
                                child_id,
                            ).error
                            dc.error("E_UNSUP", str(err))
                            return
                    intent_val, is_opt_attr, is_val_attr, intent_conflict = _classify_decl_attrs(attrs)
                    if intent_conflict:
                        cerr = builder.mark_conflict(
                            CellKey(child_id, "R4", "intent"),
                            "conflicting INTENT attributes in statement",
                            node_id=child_id,
                        ).error
                        dc.error("E_CONFLICT", str(cerr))
                        return
                    is_ext_flag = var_type == "EXTERNAL" or "EXTERNAL" in attrs
                    is_intr_flag = var_type == "INTRINSIC" or "INTRINSIC" in attrs
                    is_ptr_flag = "POINTER" in attrs
                    is_alloc_flag = "ALLOCATABLE" in attrs
                    is_tgt_flag = "TARGET" in attrs
                    is_contig_flag = "CONTIGUOUS" in attrs
                    for pos, var_item in enumerate(source_field(child, "variables")):
                        if not isinstance(var_item, SourceChild):
                            continue
                        var_node = builder.source_node(var_item.node_id)
                        raw_name = source_scalar_str(var_node, "name").strip()
                        var_name = raw_name.lower()
                        if not var_name:
                            continue
                        key = (target_scope, var_name)
                        if key in entity_counter:
                            entity_id, _preferred = entity_counter[key]
                        else:
                            entity_id = EntityID(
                                kind=(EntityKind.PROCEDURE if (is_ext_flag or is_intr_flag or is_proc_decl)
                                      else EntityKind.DATA),
                                scope=target_scope,
                                declaration_node=var_item.node_id,
                                item_position=pos,
                            )
                            entity_counter[key] = (entity_id, raw_name)
                            builder.set_entity_name(entity_id, raw_name)
                        attr_init_node: NodeID | None = None
                        attr_init_val = source_single_field(var_node, "initial_value")
                        if isinstance(attr_init_val, SourceChild):
                            attr_init_node = attr_init_val.node_id
                        attr_guard = builder.guard_arena().and_(
                            decl_guard, builder.node_guard(var_item.node_id)
                        )
                        proc_cl_val = source_scalar_int(child, "length", 0) if is_proc_decl else 0
                        proc_cl_name = source_scalar_str(child, "length_name").strip().lower() if is_proc_decl else ""
                        proc_cl_inq = source_scalar_bool(child, "length_inquiry", False) if is_proc_decl else False
                        proc_cl_def = source_scalar_bool(child, "length_deferred", False) if is_proc_decl else False
                        proc_cl_spec = source_scalar_bool(child, "length_specified", False) if is_proc_decl else False
                        proc_cl_node: NodeID | None = None
                        proc_cl_assumed = False
                        if is_proc_decl and proc_cl_spec:
                            len_fld_p = source_single_field(child, "length_expr")
                            if isinstance(len_fld_p, SourceChild):
                                proc_cl_node = len_fld_p.node_id
                            elif proc_cl_val == 0 and not proc_cl_name and not proc_cl_def:
                                proc_cl_assumed = True
                        builder.add_decl_arm(
                            CollectedDeclArm(
                                entity_id=entity_id,
                                scope_id=target_scope,
                                var_name=var_name,
                                guard=attr_guard,
                                var_type="",
                                kind_value=0,
                                kind_name="",
                                kind_selector_node=None,
                                kind_selector_token="",
                                char_len_value=proc_cl_val,
                                char_len_name=proc_cl_name,
                                char_len_inquiry=proc_cl_inq,
                                char_len_expr_node=proc_cl_node,
                                char_len_is_assumed=proc_cl_assumed,
                                char_len_deferred=proc_cl_def,
                                is_parameter=False,
                                initializer_node=attr_init_node,
                                decl_node_id=child_id,
                                origin=var_node.origin,
                                intent=intent_val,
                                is_optional=is_opt_attr,
                                is_value=is_val_attr,
                                is_attr_only=True,
                                is_external=is_ext_flag,
                                is_intrinsic=is_intr_flag,
                                is_procedure=is_proc_decl,
                                procedure_interface=proc_iface,
                                is_pointer=is_ptr_flag,
                                is_allocatable=is_alloc_flag,
                                is_target=is_tgt_flag,
                                is_contiguous=is_contig_flag,
                                is_save="SAVE" in attrs,
                            )
                        )
                        if "PUBLIC" in attrs:
                            builder.add_accessibility_record(
                                CollectedAccessibilityRecord(
                                    scope_id=target_scope,
                                    node_id=var_item.node_id,
                                    access="PUBLIC",
                                    names=(var_name,),
                                    guard=attr_guard,
                                )
                            )
                        if "PRIVATE" in attrs:
                            builder.add_accessibility_record(
                                CollectedAccessibilityRecord(
                                    scope_id=target_scope,
                                    node_id=var_item.node_id,
                                    access="PRIVATE",
                                    names=(var_name,),
                                    guard=attr_guard,
                                )
                            )
                        builder.associate_node_record(var_item.node_id, entity_id)
                        builder.associate_node_record(child_id, entity_id)
                    return

                is_standalone_dim = var_type == "DIMENSION" or (
                    var_type == ""
                    and not attrs
                    and any(
                        isinstance(vi, SourceChild)
                        and bool(source_decl_dimensions(builder.source_node(vi.node_id), child))
                        for vi in source_field(child, "variables")
                    )
                )
                if is_standalone_dim:
                    bad_dim_attrs = [a for a in attrs if a != "DIMENSION"]
                    if bad_dim_attrs:
                        family = _unsupported_family_for_attr(bad_dim_attrs[0])
                        err = builder.mark_unsupported(
                            CellKey(child_id, family, "attribute"),
                            family,
                            f"declaration attribute '{bad_dim_attrs[0]}' is not supported in M2",
                            child_id,
                        ).error
                        dc.error("E_UNSUP", str(err))
                        return
                    for pos, var_item in enumerate(source_field(child, "variables")):
                        if not isinstance(var_item, SourceChild):
                            err = builder.mark_unsupported(
                                CellKey(child_id, "R2", f"var_{pos}"),
                                "R2",
                                "split declarator list choice requires normalization before M2 collection",
                                child_id,
                            ).error
                            dc.error("E_UNSUP", str(err))
                            continue
                        var_node = builder.source_node(var_item.node_id)
                        raw_name = source_scalar_str(var_node, "name").strip()
                        var_name = raw_name.lower()
                        if not var_name:
                            continue
                        dim_specs = _resolve_decl_dimensions(builder, var_node, child)
                        if not dim_specs:
                            err = builder.mark_unsupported(
                                CellKey(var_item.node_id, "R3", "shape"),
                                "R3",
                                f"DIMENSION statement entry '{raw_name}' requires dimensions",
                                var_item.node_id,
                            ).error
                            dc.error("E_UNSUP", str(err))
                            continue
                        if not _validate_decl_dims(builder, dim_specs, var_item.node_id, raw_name, dc,
                                                   is_dummy=var_name in dummy_set,
                                                   is_cray_pointee=var_name in cray_pointee_set):
                            continue
                        key = (target_scope, var_name)
                        if key in entity_counter:
                            entity_id, _preferred = entity_counter[key]
                        else:
                            entity_id = EntityID(
                                kind=EntityKind.DATA,
                                scope=target_scope,
                                declaration_node=var_item.node_id,
                                item_position=pos,
                            )
                            entity_counter[key] = (entity_id, raw_name)
                            builder.set_entity_name(entity_id, raw_name)
                        arm = CollectedDeclArm(
                            entity_id=entity_id,
                            scope_id=target_scope,
                            var_name=var_name,
                            guard=builder.guard_arena().and_(
                                decl_guard, builder.node_guard(var_item.node_id)
                            ),
                            var_type="DIMENSION",
                            kind_value=0,
                            kind_name="",
                            kind_selector_node=None,
                            kind_selector_token="",
                            is_parameter=False,
                            initializer_node=None,
                            decl_node_id=child_id,
                            origin=var_node.origin,
                            dim_specs=dim_specs,
                        )
                        builder.add_decl_arm(arm)
                        builder.associate_node_record(var_item.node_id, entity_id)
                        builder.associate_node_record(child_id, entity_id)
                    return

                if var_type == "SAVE":
                    save_vars: list[str] = []
                    for var_item in source_field(child, "variables"):
                        if isinstance(var_item, SourceChild) and builder.has_source_node(var_item.node_id):
                            vname = source_scalar_str(builder.source_node(var_item.node_id), "name").strip().lower()
                            if vname:
                                save_vars.append(vname)
                        elif isinstance(var_item, SourceMappingValue):
                            name_entry = next(
                                (e.value for e in var_item.entries if e.key == "name"),
                                None,
                            )
                            if isinstance(name_entry, SourceScalarValue) and isinstance(name_entry.value, str):
                                vname = name_entry.value.strip().lower()
                                if vname:
                                    save_vars.append(vname)
                    common_names_list: list[str] = []
                    s_line = child.origin.source_span.start_line
                    e_line = max(s_line, child.origin.source_span.end_line)
                    sorted_sv_lines, sv_line_toks = _get_file_line_tokens(builder, child.origin.file_id)
                    sv_lo = bisect_left(sorted_sv_lines, s_line)
                    sv_hi = bisect_right(sorted_sv_lines, e_line)
                    stmt_text = "".join(
                        tok.spelling
                        for ln_sv in sorted_sv_lines[sv_lo:sv_hi]
                        for tok in sv_line_toks[ln_sv]
                    )
                    for m_cb in re.finditer(r"/\s*([A-Za-z_][A-Za-z0-9_$]*)\s*/", stmt_text):
                        common_names_list.append(m_cb.group(1).strip().lower())
                    is_bare_save = not save_vars and not common_names_list
                    builder.add_save_stmt_record(
                        CollectedSaveStmtRecord(
                            scope_id=target_scope,
                            node_id=child_id,
                            var_names=tuple(save_vars),
                            common_names=tuple(common_names_list),
                            is_bare=is_bare_save,
                            guard=decl_guard,
                            origin=child.origin,
                        )
                    )
                    return

                if var_type == "NAMELIST":
                    nml_name = source_scalar_str(child, "common_name").strip().lower()
                    nml_vars: list[str] = []
                    for var_item in source_field(child, "variables"):
                        if isinstance(var_item, SourceChild):
                            var_node = builder.source_node(var_item.node_id)
                            vname = source_scalar_str(var_node, "name").strip().lower()
                            if vname:
                                nml_vars.append(vname)
                    if nml_name and nml_vars:
                        builder.add_namelist_record(
                            CollectedNamelistRecord(
                                scope_id=target_scope,
                                node_id=child_id,
                                group_name=nml_name,
                                member_names=tuple(nml_vars),
                                guard=decl_guard,
                                origin=child.origin,
                            )
                        )
                    return

                if var_type == "COMMON":
                    arena_cb = builder.guard_arena()
                    effective_cb_guard = decl_guard
                    if decl_guard != arena_cb.true():
                        act_macros, fdef_macros = _build_macros_for_file(target_scope.file_id)
                        eval_cb = evaluate_guard_in_build(
                            decl_guard, arena_cb, act_macros, fdef_macros
                        )
                        if eval_cb is False:
                            return
                        if eval_cb is True:
                            effective_cb_guard = arena_cb.true()
                    cname = source_scalar_str(child, "common_name").strip().lower()
                    cb_names: list[str] = []
                    cb_nodes: list[NodeID] = []
                    for pos, var_item in enumerate(source_field(child, "variables")):
                        if not isinstance(var_item, SourceChild):
                            continue
                        var_node = builder.source_node(var_item.node_id)
                        raw_name = source_scalar_str(var_node, "name").strip()
                        var_name = raw_name.lower()
                        if not var_name:
                            continue
                        cb_names.append(var_name)
                        cb_nodes.append(var_item.node_id)
                        dim_specs = _resolve_decl_dimensions(builder, var_node, child)
                        if dim_specs:
                            if not _validate_decl_dims(
                                builder,
                                dim_specs,
                                var_item.node_id,
                                raw_name,
                                dc,
                                is_dummy=var_name in dummy_set,
                            ):
                                continue
                            key = (target_scope, var_name)
                            if key in entity_counter:
                                entity_id, _preferred = entity_counter[key]
                            else:
                                entity_id = EntityID(
                                    kind=EntityKind.DATA,
                                    scope=target_scope,
                                    declaration_node=var_item.node_id,
                                    item_position=pos,
                                )
                                entity_counter[key] = (entity_id, raw_name)
                                builder.set_entity_name(entity_id, raw_name)
                            arm = CollectedDeclArm(
                                entity_id=entity_id,
                                scope_id=target_scope,
                                var_name=var_name,
                                guard=arena_cb.and_(
                                    effective_cb_guard, builder.node_guard(var_item.node_id)
                                ),
                                var_type="DIMENSION",
                                kind_value=0,
                                kind_name="",
                                kind_selector_node=None,
                                kind_selector_token="",
                                is_parameter=False,
                                initializer_node=None,
                                decl_node_id=child_id,
                                origin=var_node.origin,
                                dim_specs=dim_specs,
                            )
                            builder.add_decl_arm(arm)
                            builder.associate_node_record(var_item.node_id, entity_id)
                    if cb_names:
                        builder.add_common_block(
                            CollectedCommonBlockRecord(
                                block_name=cname,
                                scope_id=target_scope,
                                node_id=child_id,
                                member_names=tuple(cb_names),
                                member_nodes=tuple(cb_nodes),
                                guard=effective_cb_guard,
                                origin=child.origin,
                            )
                        )
                    return

                if not _is_supported_decl_type(var_type):
                    family = _unsupported_family_for_type(var_type)
                    err = builder.mark_unsupported(
                        CellKey(child_id, family, "type"),
                        family,
                        f"declaration type '{var_type}' is not supported in M2",
                        child_id,
                    ).error
                    dc.error("E_UNSUP", str(err))
                    return

                bad_attrs = [attr for attr in attrs if attr not in _SUPPORTED_ATTRS]
                if bad_attrs:
                    family = _unsupported_family_for_attr(bad_attrs[0])
                    err = builder.mark_unsupported(
                        CellKey(child_id, family, "attribute"),
                        family,
                        f"declaration attribute '{bad_attrs[0]}' is not supported in M2",
                        child_id,
                    ).error
                    dc.error("E_UNSUP", str(err))
                    return
                is_parameter = "PARAMETER" in attrs
                intent_val, is_opt_attr, is_val_attr, intent_conflict = _classify_decl_attrs(attrs)
                if intent_conflict:
                    cerr = builder.mark_conflict(
                        CellKey(child_id, "R4", "intent"),
                        "conflicting INTENT attributes in declaration",
                        node_id=child_id,
                    ).error
                    dc.error("E_CONFLICT", str(cerr))
                    return

                kind_value = source_scalar_int(child, "kind", 0)
                if var_type == "BYTE":
                    var_type = "INTEGER"
                    if kind_value == 0:
                        kind_value = 1
                kind_name = source_scalar_str(child, "kind_name").strip().lower()
                kind_selector_node: NodeID | None = None
                kind_selector_token = ""
                ks_field = source_single_field(child, "kind_selector")
                if isinstance(ks_field, SourceTypeSelectorSyntax):
                    if isinstance(ks_field.expression, SourceChild):
                        kind_selector_node = ks_field.expression.node_id
                    elif isinstance(ks_field.expression, SourceToken):
                        kind_selector_token = ks_field.expression.spelling.strip()
                kind_value, kind_selector_token = normalize_complex_star_kind(
                    var_type, kind_value, kind_selector_token, ks_field
                )

                decl_len_val = 0
                decl_len_name = ""
                decl_len_inq = False
                decl_len_spec = False
                decl_len_deferred = False
                decl_len_expr_node: NodeID | None = None
                if var_type == "CHARACTER":
                    decl_len_deferred = source_scalar_bool(child, "length_deferred", False)
                    decl_len_val = source_scalar_int(child, "length", 0)
                    decl_len_name = source_scalar_str(child, "length_name").strip().lower()
                    decl_len_inq = source_scalar_bool(child, "length_inquiry", False)
                    decl_len_spec = source_scalar_bool(child, "length_specified", False)
                    ls_field = source_single_field(child, "length_selector")
                    if isinstance(ls_field, SourceTypeSelectorSyntax):
                        ls_expr = ls_field.expression
                        if isinstance(ls_expr, SourceSequenceValue) and ls_expr.items:
                            len_part = ls_expr.items[0]
                            if isinstance(len_part, SourceChild):
                                decl_len_expr_node = len_part.node_id
                            elif isinstance(len_part, SourceToken) and len_part.spelling.strip().isdigit():
                                decl_len_val = int(len_part.spelling.strip())
                            if len(ls_expr.items) >= 2:
                                kind_part = ls_expr.items[1]
                                if isinstance(kind_part, SourceChild) and kind_selector_node is None:
                                    kind_selector_node = kind_part.node_id
                                elif isinstance(kind_part, SourceToken) and not kind_selector_token:
                                    kind_selector_token = kind_part.spelling.strip()
                        elif isinstance(ls_expr, SourceChild):
                            decl_len_expr_node = ls_expr.node_id
                        elif isinstance(ls_expr, SourceToken) and ls_expr.spelling.strip().isdigit():
                            decl_len_val = int(ls_expr.spelling.strip())

                var_items = list(source_field(child, "variables"))
                if (
                    len(var_items) > 1
                    and var_type not in (
                        "", "IMPLICIT", "PARAMETER", "DIMENSION", "COMMON",
                        "EQUIVALENCE", "NAMELIST", "SAVE", "DATA",
                        "EXTERNAL", "INTRINSIC", "PUBLIC", "PRIVATE",
                    )
                    and all(isinstance(vi, SourceChild) and builder.has_source_node(vi.node_id) for vi in var_items)
                ):
                    def _is_bare_decl(vn: SourceNode) -> bool:
                        if source_decl_dimensions(vn, child):
                            return False
                        if source_scalar_bool(vn, "length_specified", False):
                            return False
                        init_v = source_single_field(vn, "initial_value")
                        if init_v is not None and not isinstance(init_v, NoSourceValue):
                            return False
                        ls_v = source_single_field(vn, "length_selector")
                        if ls_v is not None and not isinstance(ls_v, NoSourceValue):
                            return False
                        return True

                    merged_items: list[tuple[SourceChild, str]] = []

                    def _line_tokens(fid: FileID, line_no: int) -> list[tuple[int, int, str]]:
                        return _get_stripped_line_tokens(builder, fid, line_no)

                    for vi in var_items:
                        assert isinstance(vi, SourceChild)
                        vn = builder.source_node(vi.node_id)
                        rname = source_scalar_str(vn, "name").strip()
                        if (
                            merged_items
                            and rname
                            and _is_bare_decl(vn)
                        ):
                            prev_vi, prev_name = merged_items[-1]
                            prev_vn = builder.source_node(prev_vi.node_id)
                            ps = prev_vn.origin.source_span
                            cs = vn.origin.source_span
                            if (
                                prev_name
                                and _is_bare_decl(prev_vn)
                                and prev_vn.origin.file_id == vn.origin.file_id
                                and ps.start_line == ps.end_line == cs.start_line == cs.end_line
                                and ps.end_column <= cs.start_column
                            ):
                                ltoks = _line_tokens(vn.origin.file_id, cs.start_line)
                                sep_toks = [
                                    sp_t
                                    for tc0, tc1, sp_t in ltoks
                                    if tc1 >= ps.end_column and tc0 <= cs.start_column and sp_t in (",", "(", ")", "=", "*", "/", "::")
                                ]
                                if ltoks and not sep_toks:
                                    merged_items[-1] = (prev_vi, prev_name + rname)
                                    continue
                        merged_items.append((vi, rname))
                else:
                    merged_items = [
                        (
                            vi,
                            source_scalar_str(builder.source_node(vi.node_id), "name").strip()
                            if isinstance(vi, SourceChild) and builder.has_source_node(vi.node_id)
                            else "",
                        )
                        for vi in var_items
                    ]

                for pos, (var_item, merged_raw_name) in enumerate(merged_items):
                    if not isinstance(var_item, SourceChild):
                        err = builder.mark_unsupported(
                            CellKey(child_id, "R2", f"var_{pos}"),
                            "R2",
                            "split declarator list choice requires normalization before M2 collection",
                            child_id,
                        ).error
                        dc.error("E_UNSUP", str(err))
                        continue
                    var_node = builder.source_node(var_item.node_id)
                    raw_name = merged_raw_name or source_scalar_str(var_node, "name").strip()
                    var_name = raw_name.lower()
                    if not var_name:
                        continue
                    if (
                        unit.unit_kind == "Function"
                        and unit.has_explicit_result_clause
                        and var_name == unit.name
                    ):
                        cerr = builder.mark_conflict(
                            CellKey(var_item.node_id, "R4", "result_shadow"),
                            f"function name '{raw_name}' cannot be declared when RESULT('{unit.result_name}') is specified",
                            subject=unit.proc_entity_id,
                            guard=decl_guard,
                            node_id=var_item.node_id,
                        ).error
                        dc.error("E_CONFLICT", str(cerr))
                        continue
                    dim_specs = _resolve_decl_dimensions(builder, var_node, child)
                    if not _validate_decl_dims(
                        builder,
                        dim_specs,
                        var_item.node_id,
                        raw_name,
                        dc,
                        is_dummy=var_name in dummy_set,
                        is_parameter=is_parameter,
                        is_cray_pointee=var_name in cray_pointee_set,
                    ):
                        continue
                    from_fn_hdr = False
                    if (
                        unit.unit_kind == "Function"
                        and var_type == "CHARACTER"
                        and var_name == unit.result_name
                        and not seen_header_char_decl
                        and child.origin.file_id == unit_node.origin.file_id
                        and child.origin.source_span.start_line == unit_node.origin.source_span.start_line
                    ):
                        from_fn_hdr = True
                        seen_header_char_decl = True
                    v_len_val = 0
                    v_len_name = ""
                    v_len_inq = False
                    v_len_expr: NodeID | None = None
                    v_is_assumed = False
                    v_is_deferred = decl_len_deferred
                    if var_type == "CHARACTER":
                        var_ls = source_single_field(var_node, "length_selector")
                        var_cl = source_scalar_int(var_node, "char_len", 0)
                        if isinstance(var_ls, SourceTypeSelectorSyntax):
                            v_ls_expr = var_ls.expression
                            first = (
                                v_ls_expr.items[0]
                                if isinstance(v_ls_expr, SourceSequenceValue) and v_ls_expr.items
                                else v_ls_expr
                            )
                            if isinstance(first, SourceChild):
                                v_len_expr = first.node_id
                            elif isinstance(first, SourceToken) and first.spelling.strip() == ":":
                                v_is_deferred = True
                            elif isinstance(first, SourceToken) and first.spelling.strip().isdigit():
                                v_len_val = int(first.spelling.strip())
                            elif (
                                var_cl == -1
                                or (isinstance(first, SourceToken) and first.spelling.strip() == "*")
                                or isinstance(first, NoSourceValue)
                            ):
                                v_is_assumed = True
                        elif var_cl > 0 and (var_cl != decl_len_val or decl_len_val == 0):
                            v_len_val = var_cl
                        else:
                            v_len_expr = decl_len_expr_node
                            v_len_name = decl_len_name
                            v_len_inq = decl_len_inq
                            if decl_len_val > 0:
                                v_len_val = decl_len_val
                            elif decl_len_val == -1 or var_cl == -1:
                                if v_len_expr is None and not v_len_name:
                                    v_is_assumed = True
                            elif (
                                from_fn_hdr
                                and v_len_expr is None
                                and not v_len_name
                                and (
                                    unit.prefix_return_len_is_assumed
                                    or unit.prefix_return_len_node is not None
                                    or unit.prefix_return_len > 0
                                )
                            ):
                                if unit.prefix_return_len_is_assumed:
                                    v_is_assumed = True
                                elif unit.prefix_return_len_node is not None:
                                    v_len_expr = unit.prefix_return_len_node
                                elif unit.prefix_return_len > 0:
                                    v_len_val = unit.prefix_return_len
                            elif not decl_len_spec and v_len_expr is None and not v_len_name:
                                v_len_val = 1
                    elif source_scalar_int(var_node, "char_len", 0) != 0:
                        err = builder.mark_unsupported(
                            CellKey(var_item.node_id, "R3", "char_len"),
                            "R3",
                            f"character length declarations are not supported in M2: '{raw_name}'",
                            var_item.node_id,
                        ).error
                        dc.error("E_UNSUP", str(err))
                        continue

                    init_node: NodeID | None = None
                    init_val = source_single_field(var_node, "initial_value")
                    if isinstance(init_val, SourceChild):
                        init_node = init_val.node_id
                    if is_parameter and init_node is None:
                        err = builder.mark_unsupported(
                            CellKey(var_item.node_id, "R2", "param_init"),
                            "R2",
                            f"PARAMETER '{raw_name}' requires an initializer expression",
                            var_item.node_id,
                        ).error
                        dc.error("E_UNSUP", str(err))
                        continue

                    key = (target_scope, var_name)
                    is_proc_var = "EXTERNAL" in attrs and "POINTER" in attrs
                    if key in entity_counter:
                        entity_id, preferred = entity_counter[key]
                    else:
                        entity_id = EntityID(
                            kind=EntityKind.PROCEDURE if is_proc_var else EntityKind.DATA,
                            scope=target_scope,
                            declaration_node=var_item.node_id,
                            item_position=pos,
                        )
                        preferred = raw_name
                        entity_counter[key] = (entity_id, preferred)
                        builder.set_entity_name(entity_id, preferred)

                    arm = CollectedDeclArm(
                        entity_id=entity_id,
                        scope_id=target_scope,
                        var_name=var_name,
                        guard=builder.guard_arena().and_(
                            decl_guard, builder.node_guard(var_item.node_id)
                        ),
                        var_type=var_type,
                        kind_value=kind_value,
                        kind_name=kind_name,
                        kind_selector_node=kind_selector_node,
                        kind_selector_token=kind_selector_token,
                        is_parameter=is_parameter,
                        initializer_node=init_node,
                        decl_node_id=child_id,
                        origin=var_node.origin,
                        char_len_value=v_len_val,
                        char_len_name=v_len_name,
                        char_len_inquiry=v_len_inq,
                        char_len_expr_node=v_len_expr,
                        char_len_is_assumed=v_is_assumed,
                        dim_specs=dim_specs,
                        intent=intent_val,
                        is_optional=is_opt_attr,
                        is_value=is_val_attr,
                        is_from_function_header=from_fn_hdr,
                        is_external="EXTERNAL" in attrs,
                        is_procedure=is_proc_var,
                        is_pointer="POINTER" in attrs,
                        is_allocatable="ALLOCATABLE" in attrs,
                        is_target="TARGET" in attrs,
                        is_contiguous="CONTIGUOUS" in attrs,
                        char_len_deferred=v_is_deferred,
                        is_save="SAVE" in attrs,
                    )
                    builder.add_decl_arm(arm)
                    if "PUBLIC" in attrs:
                        builder.add_accessibility_record(
                            CollectedAccessibilityRecord(
                                scope_id=target_scope,
                                node_id=var_item.node_id,
                                access="PUBLIC",
                                names=(var_name,),
                                guard=arm.guard,
                            )
                        )
                    if "PRIVATE" in attrs:
                        builder.add_accessibility_record(
                            CollectedAccessibilityRecord(
                                scope_id=target_scope,
                                node_id=var_item.node_id,
                                access="PRIVATE",
                                names=(var_name,),
                                guard=arm.guard,
                            )
                        )
                    builder.associate_node_record(var_item.node_id, entity_id)
                    builder.associate_node_record(child_id, entity_id)

            def _collect_nested_formats(root_id: NodeID, target_scope: ScopeID) -> None:
                root_node = builder.source_node(root_id)
                rtag = str(root_node.node_id.structural_path[1]) if len(root_node.node_id.structural_path) > 1 else ""
                if rtag in ("Format", "BlockConstruct"):
                    return

                def _non_block_node(nid: NodeID) -> SourceNode | None:
                    if not builder.has_source_node(nid):
                        return None
                    sn = builder.source_node(nid)
                    stag = str(sn.node_id.structural_path[1]) if len(sn.node_id.structural_path) > 1 else ""
                    if stag == "BlockConstruct":
                        return None
                    return sn

                for nested_id in iter_source_nested_stmt_ids(SourceChild(root_id), _non_block_node):
                    if nested_id == root_id:
                        continue
                    nnode = builder.source_node(nested_id)
                    ntag = str(nnode.node_id.structural_path[1]) if len(nnode.node_id.structural_path) > 1 else ""
                    if ntag == "Format":
                        _collect_node_decl(nested_id, target_scope)

            for _phase, child_id in iter_unit_body_nodes(builder, unit_node):
                _collect_node_decl(child_id, unit.unit_scope)
                _collect_nested_formats(child_id, unit.unit_scope)

            pending_blocks = list(builder.blocks_in_scope(unit.unit_scope))
            while pending_blocks:
                blk = pending_blocks.pop(0)
                blk_node = builder.source_node(blk.block_node_id)
                for b_nid in _iter_block_body_node_ids(builder, blk_node):
                    _collect_node_decl(b_nid, blk.block_scope)
                    _collect_nested_formats(b_nid, blk.block_scope)
                pending_blocks.extend(builder.blocks_in_scope(blk.block_scope))

            contained_names = contained_names_by_parent.get(unit.unit_scope, ())
            all_dummy_set = {d.lower() for d in unit.dummy_names}
            for ent_u in unit.entries:
                all_dummy_set.update(d.lower() for d in ent_u.dummy_names)
            for iface_rec in builder.interfaces_in_scope(unit.unit_scope):
                for ent_idx, ent in enumerate(iface_rec.entries):
                    pname = ent.proc_name.strip().lower()
                    if not pname or pname == unit.name or ent.is_module_procedure or pname in contained_names:
                        continue
                    is_dum_proc = pname in all_dummy_set
                    key = (unit.unit_scope, pname)
                    existing_arms = builder.decl_arms_for_key(unit.unit_scope, pname)
                    if any(a.is_procedure or a.is_external for a in existing_arms):
                        continue
                    is_attr_ptr_proc = (
                        bool(existing_arms)
                        and all(a.is_attr_only for a in existing_arms)
                        and any(a.is_pointer for a in existing_arms)
                    )
                    if not is_dum_proc and not is_attr_ptr_proc and unit.unit_scope.kind is ScopeKind.MODULE:
                        continue
                    if not is_dum_proc and existing_arms and not is_attr_ptr_proc:
                        continue
                    if key in entity_counter:
                        entity_id, _ = entity_counter[key]
                    else:
                        entity_id = EntityID(
                            kind=EntityKind.PROCEDURE,
                            scope=unit.unit_scope,
                            declaration_node=ent.node_id,
                            item_position=ent_idx,
                        )
                        entity_counter[key] = (entity_id, pname)
                        builder.set_entity_name(entity_id, pname)
                    builder.add_decl_arm(
                        CollectedDeclArm(
                            entity_id=entity_id,
                            scope_id=unit.unit_scope,
                            var_name=pname,
                            guard=ent.guard,
                            var_type="",
                            kind_value=0,
                            kind_name="",
                            kind_selector_node=None,
                            kind_selector_token="",
                            is_parameter=False,
                            initializer_node=None,
                            decl_node_id=ent.node_id,
                            origin=iface_rec.origin,
                            is_attr_only=True,
                            is_external=True,
                            is_procedure=True,
                            procedure_interface=pname,
                        )
                    )

        # Statement-function detection runs AFTER all units' declarations and USE statements
        # have been collected, so USE-imported arrays in any module ordering are visible.
        use_by_scope_sf: dict[ScopeID, list[CollectedUseRecord]] = {}
        for ur_sf in builder.all_use_records():
            use_by_scope_sf.setdefault(ur_sf.scope_id, []).append(ur_sf)
        decls_map_sf = builder.scope_decls_by_key()
        for unit in all_units_dc:
            unit_node = builder.source_node(unit.unit_node_id)
            if builder.is_external_file(unit.unit_node_id.origin.file_id):
                continue
            arena = builder.guard_arena()
            executable_guard = arena.false()
            for phase, stmt_id in iter_unit_body_nodes(builder, unit_node):
                if phase.value not in ("execution", "guarded"):
                    continue
                stmt = builder.source_node(stmt_id)
                if stmt.kind is SourceNodeKind.DECLARATION:
                    continue
                stmt_guard = builder.node_guard(stmt_id)
                eligible_guard = arena.and_(stmt_guard, arena.not_(executable_guard))
                if arena.satisfiable(eligible_guard) is Proof.NO:
                    continue
                path = stmt.node_id.structural_path
                if len(path) < 2 or path[1] != "Assignment":
                    executable_guard = arena.or_(executable_guard, stmt_guard)
                    continue
                target = source_single_field(stmt, "target")
                value = source_single_field(stmt, "value")
                if not isinstance(target, SourceChild) or not isinstance(value, SourceChild):
                    executable_guard = arena.or_(executable_guard, stmt_guard)
                    continue
                parts = source_array_subscripts(builder.source_node(target.node_id))
                if parts is None or not parts[0]:
                    executable_guard = arena.or_(executable_guard, stmt_guard)
                    continue
                name, subscripts = parts
                assert name is not None
                low_sf_target = name.lower()
                key = (unit.unit_scope, low_sf_target)
                arms = builder.decl_arms_for_key(unit.unit_scope, low_sf_target)
                is_declared_array = any(
                    arm.dim_specs and arena.satisfiable(arena.and_(eligible_guard, arm.guard)) is not Proof.NO
                    for arm in arms
                )
                if not is_declared_array and not arms:
                    walk_sf: ScopeID | None = unit.unit_scope
                    while walk_sf is not None and not is_declared_array:
                        if walk_sf != unit.unit_scope:
                            w_arms = decls_map_sf.get((walk_sf, low_sf_target), ())
                            if any(
                                a.dim_specs and arena.satisfiable(arena.and_(eligible_guard, a.guard)) is not Proof.NO
                                for a in w_arms
                            ):
                                is_declared_array = True
                                break
                            if w_arms:
                                break
                        for ur_sf in use_by_scope_sf.get(walk_sf, ()):
                            if arena.satisfiable(arena.and_(eligible_guard, ur_sf.guard)) is Proof.NO:
                                continue
                            orig_sf_name: str | None = None
                            if ur_sf.only_flag:
                                for loc_n, orig_n in ur_sf.rename_pairs:
                                    if loc_n == low_sf_target:
                                        orig_sf_name = orig_n
                                        break
                            else:
                                renamed = [orig_n for loc_n, orig_n in ur_sf.rename_pairs if loc_n == low_sf_target]
                                orig_sf_name = renamed[0] if renamed else low_sf_target
                            if orig_sf_name is None:
                                continue
                            m_scope_sf = mod_scope_by_name_sf.get(ur_sf.module_name)
                            if m_scope_sf is not None:
                                m_arms_sf = decls_map_sf.get((m_scope_sf, orig_sf_name), ())
                                if any(a.dim_specs for a in m_arms_sf):
                                    is_declared_array = True
                                    break
                        walk_sf = builder.parent_scope_of(walk_sf)
                if is_declared_array:
                    executable_guard = arena.or_(executable_guard, stmt_guard)
                    continue
                dummy_ids: list[NodeID] = []
                dummy_names: list[str] = []
                for sub in subscripts:
                    if sub.is_range or sub.expr_node is None:
                        break
                    dummy = builder.source_node(sub.expr_node)
                    dpath = dummy.node_id.structural_path
                    if len(dpath) < 2 or dpath[1] != "Identifier":
                        break
                    dummy_name = source_scalar_str(dummy, "name").strip().lower()
                    if not dummy_name:
                        break
                    dummy_ids.append(sub.expr_node)
                    dummy_names.append(dummy_name)
                if len(dummy_names) != len(subscripts):
                    executable_guard = arena.or_(executable_guard, stmt_guard)
                    continue
                if arena.implies(stmt_guard, eligible_guard) is not Proof.YES:
                    err = builder.mark_unsupported(CellKey(stmt_id, "R4", "stmt_func_phase"), "R4",
                        "statement function and executable assignment share a source node under different guards",
                        stmt_id).error
                    dc.error("E_UNSUP", str(err))
                    continue
                if len(set(dummy_names)) != len(dummy_names):
                    err = builder.mark_conflict(CellKey(stmt_id, "R4", "stmt_func_dummies"),
                                                "duplicate statement-function dummy",
                                                node_id=stmt_id).error
                    dc.error("E_CONFLICT", str(err))
                    continue
                entity = entity_counter[key][0] if key in entity_counter else EntityID(
                    EntityKind.PROCEDURE, unit.unit_scope, stmt_id, 0)
                builder.set_entity_name(entity, name)
                dummy_scope = ScopeID(unit.file_id, unit.unit_scope, ScopeKind.SYNTHETIC, stmt_id)
                builder.add_scope(dummy_scope)
                dummy_entities = tuple(EntityID(EntityKind.DATA, dummy_scope, nid, pos)
                                       for pos, nid in enumerate(dummy_ids))
                for entity_id, dummy_name in zip(dummy_entities, dummy_names):
                    builder.set_entity_name(entity_id, dummy_name)
                builder.add_stmt_func(CollectedStmtFuncRecord(
                    entity, unit.unit_scope, name.lower(), eligible_guard,
                    stmt_id, value.node_id, tuple(dummy_names), tuple(dummy_ids),
                    dummy_entities, stmt.origin))

        # Inherit missing dummy/interface declarations for separate MODULE PROCEDUREs in SUBMODULEs or MODULEs.
        modules_by_name_dc: dict[str, list[Any]] = {}
        units_by_scope_dc = {u.unit_scope: u for u in builder.units()}
        for u_dc in all_units_dc:
            if u_dc.unit_kind == "Module":
                modules_by_name_dc.setdefault(u_dc.name, []).append(u_dc)

        for unit in all_units_dc:
            if not (
                unit.is_module_procedure
                and unit.parent_scope is not None
                and unit.parent_scope.kind in (ScopeKind.SUBMODULE, ScopeKind.MODULE)
            ):
                continue
            parent_u = units_by_scope_dc.get(unit.parent_scope)
            if unit.parent_scope.kind is ScopeKind.MODULE:
                search_mod_scopes = [unit.parent_scope]
            else:
                anc_name = (
                    parent_u.ancestor_module_name
                    if parent_u is not None and parent_u.ancestor_module_name
                    else unit.enclosing_module_name
                )
                search_mod_scopes = [anc_u.unit_scope for anc_u in modules_by_name_dc.get(anc_name, ())]
            matched_iproc = None
            for mscope in search_mod_scopes:
                for irec in builder.interfaces_in_scope(mscope):
                    for ip in irec.entries:
                        if ip.proc_name == unit.name and ip.is_module_procedure:
                            matched_iproc = ip
                            break
                    if matched_iproc is not None:
                        break
                if matched_iproc is not None:
                    break
            if matched_iproc is None:
                continue
            for d_idx, dname in enumerate(unit.dummy_names):
                d_key = (unit.unit_scope, dname)
                existing_d = builder.decl_arms_for_key(unit.unit_scope, dname)
                d_attrs = matched_iproc.param_attrs.get(dname, ())
                is_proc_d = "EXTERNAL" in d_attrs or any(pa.upper().startswith("PROCEDURE") for pa in d_attrs)
                if existing_d and not (is_proc_d and not any(a.is_procedure or a.is_external for a in existing_d)):
                    continue
                if d_key in entity_counter:
                    eid_d, _ = entity_counter[d_key]
                else:
                    eid_d = EntityID(
                        kind=EntityKind.PROCEDURE if is_proc_d else EntityKind.DATA,
                        scope=unit.unit_scope,
                        declaration_node=unit.dummy_node_ids[d_idx] if d_idx < len(unit.dummy_node_ids) else unit.unit_node_id,
                        item_position=d_idx,
                    )
                    entity_counter[d_key] = (eid_d, dname)
                    builder.set_entity_name(eid_d, dname)
                raw_vt = matched_iproc.param_types.get(dname, "")
                intent_d = ""
                proc_iface_d = ""
                for a in d_attrs:
                    if a.startswith("INTENT(") and a.endswith(")"):
                        intent_d = a[7:-1].strip().upper()
                    elif a.upper().startswith("PROCEDURE(") and a.endswith(")"):
                        proc_iface_d = a[10:-1].strip().lower()
                builder.add_decl_arm(
                    CollectedDeclArm(
                        entity_id=eid_d,
                        scope_id=unit.unit_scope,
                        var_name=dname,
                        guard=builder.node_guard(unit.unit_node_id),
                        var_type=raw_vt if not is_proc_d else "",
                        kind_value=0,
                        kind_name="",
                        kind_selector_node=None,
                        kind_selector_token="",
                        is_parameter=False,
                        initializer_node=None,
                        decl_node_id=unit.dummy_node_ids[d_idx] if d_idx < len(unit.dummy_node_ids) else unit.unit_node_id,
                        origin=builder.source_node(unit.unit_node_id).origin,
                        is_attr_only=is_proc_d or not bool(raw_vt),
                        intent=intent_d,
                        is_optional="OPTIONAL" in d_attrs,
                        is_value="VALUE" in d_attrs,
                        is_external=is_proc_d,
                        is_procedure=is_proc_d,
                        procedure_interface=(
                            proc_iface_d
                            if proc_iface_d
                            else f"__type__:{raw_vt}"
                            if (is_proc_d and raw_vt)
                            else ""
                        ),
                        char_len_value=matched_iproc.param_lengths.get(dname, 0),
                    )
                )

        ctx.declarations_collected = StageToken("declaration-collect", self.name, ())
        if dc.has_errors:
            return PassResult.failure(dc, partial_output=input_data)
        return PassResult.success(input_data, diagnostics=dc)
