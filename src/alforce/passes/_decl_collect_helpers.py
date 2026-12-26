"""Derived-type, interface, dimension, attribute, and token helpers for DeclarationCollectPass."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from typing import Any

from alforce.hir.associations import (
    CollectedAccessibilityRecord,
)
from alforce.hir.guards import Proof
from alforce.hir.semantic_builder import (
    CellKey,
    CollectedDerivedTypeRecord,
    CollectedInterfaceProcedure,
    CollectedInterfaceRecord,
    CollectedTypeBindingRecord,
    CollectedTypeMemberRecord,
    SemanticBuilder,
    SourceDimSpec,
    normalize_derived_type_spelling,
    source_decl_dimension_arms,
    source_field,
    source_scalar_bool,
    source_scalar_int,
    source_scalar_str,
    source_single_field,
)
from alforce.hir.semantic_values import EntityID, EntityKind, FileID, GuardID, NodeID, OriginID, ScopeID, TypeID
from alforce.hir.source_normalization import program_text_events
from alforce.hir.source_model import (
    SourceChild,
    SourceChoice,
    SourceForm,
    SourceMappingValue,
    SourceNode,
    SourceScalarValue,
    SourceSequenceValue,
    SourceToken,
    SourceTokenSlice,
    SourceTypeSelectorSyntax,
    SourceUnitBodySyntax,
)
from alforce.passes.infrastructure import (
    DiagnosticCollector,
)
from alforce.passes.scope_collect import (
    extract_interface_procs_from_source,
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
            m_dim_arms = source_decl_dimension_arms(builder, mnode, mnode)
            for _dg, m_dims in m_dim_arms:
                if not _validate_decl_dims(
                    builder, m_dims, mnode.node_id, raw_mname, dc, is_dummy=False
                ):
                    return
            init_fld = source_single_field(mnode, "initial_value")
            init_nid = init_fld.node_id if isinstance(init_fld, SourceChild) else None
            arena_m = builder.guard_arena()
            mem_base_guard = builder.node_guard(mnode.node_id)
            effective_dim_arms = m_dim_arms if m_dim_arms else ((arena_m.true(), ()),)
            associated_mnode = False
            for _dg, m_dims in effective_dim_arms:
                mem_g = arena_m.and_(mem_base_guard, _dg)
                if arena_m.satisfiable(mem_g) is Proof.NO:
                    continue
                comp_eid = EntityID(
                    kind=EntityKind.PROCEDURE if m_is_proc else EntityKind.DATA,
                    scope=scope_id,
                    declaration_node=mnode.node_id,
                    item_position=len(members),
                )
                builder.set_entity_name(comp_eid, raw_mname)
                if not associated_mnode:
                    builder.associate_node_record(mnode.node_id, comp_eid)
                    associated_mnode = True
                members.append(
                    CollectedTypeMemberRecord(
                        entity_id=comp_eid,
                        name=mname,
                        raw_name=raw_mname,
                        node_id=mnode.node_id,
                        guard=mem_g,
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


def _recover_assumed_rank_dims(
    builder: SemanticBuilder,
    var_node: SourceNode,
    decl_node: SourceNode | None,
    dim_specs: tuple[SourceDimSpec, ...],
) -> tuple[SourceDimSpec, ...]:
    """Recover assumed-rank `a(..)` from SourceTextEvents when encoded as two deferred dims."""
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


def _resolve_decl_dimension_arms(
    builder: SemanticBuilder,
    var_node: SourceNode,
    decl_node: SourceNode | None,
) -> tuple[tuple[GuardID, tuple[SourceDimSpec, ...]], ...]:
    """Decode guarded array dimension arms and recover assumed-rank `a(..)` from SourceTextEvents."""
    return tuple(
        (arm_guard, _recover_assumed_rank_dims(builder, var_node, decl_node, dim_specs))
        for arm_guard, dim_specs in source_decl_dimension_arms(builder, var_node, decl_node)
    )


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
                if sf.file_id in raw_by_fid:
                    continue
                lmap = raw_by_fid.setdefault(sf.file_id, {})
                fixed_form = builder.source_form_for_file(sf.file_id) is SourceForm.FIXED
                for _ev, tokens in program_text_events(sf, fixed_form=fixed_form):
                    for tok in tokens:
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
                if sf.file_id in by_fid:
                    continue
                items: list[tuple[int, int, tuple[Any, ...]]] = []
                fixed_form = builder.source_form_for_file(sf.file_id) is SourceForm.FIXED
                for ev, tokens in program_text_events(sf, fixed_form=fixed_form):
                    sp_ev = ev.origin.source_span
                    items.append((sp_ev.start_line, sp_ev.end_line, tokens))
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
    for ev_toks in matched:
        for tok in ev_toks:
            s = tok.spelling.strip()
            if s:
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
    bind_c_exprs = _mapping_entries(source_single_field(node, "bind_c_name_exprs"))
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
        if (
            pname in mod_proc_set
            and pname not in tok_procs
            and pname not in ret_types
            and pname not in res_names
            and pname not in param_types_map
            and pname not in proc_params_map
            and pname not in bind_c_names
            and pname not in bind_c_params_map
            and pname not in bind_c_res_map
        ):
            continue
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
        bc_expr_val = bind_c_exprs.get(pname)
        bc_expr_node = (
            bc_expr_val.node_id if isinstance(bc_expr_val, SourceChild) else None
        )
        is_bc = bool(raw_bcn) or bool(tp.get("is_bind_c"))
        if bc_expr_node is not None and builder.has_source_node(bc_expr_node):
            is_bc = True
        if not raw_bcn and is_bc and bc_expr_node is None and tp.get("bind_c_name") is not None:
            raw_bcn = str(tp["bind_c_name"])
        res_name_d = (_scalar(res_names.get(pname)).strip().lower() or str(tp.get("result_name") or pname).lower())
        raw_rdims = tp.get("result_dims") or pdims.get(res_name_d, ())
        rdims_t = tuple(str(x) for x in raw_rdims) if isinstance(raw_rdims, (tuple, list)) else ()
        raw_rattrs = tp.get("result_attrs")
        rattrs_t = tuple(str(x) for x in raw_rattrs) if isinstance(raw_rattrs, tuple) else ()
        raw_rlen = tp.get("return_length")
        rlen_t = raw_rlen if isinstance(raw_rlen, int) and not isinstance(raw_rlen, bool) else 0
        raw_tuses = tp.get("uses")
        tp_uses: tuple[tuple[str, bool, tuple[tuple[str, str], ...]], ...] = (
            raw_tuses if isinstance(raw_tuses, tuple) else ()
        )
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
                bind_c_name_expr_node=bc_expr_node,
                result_dims=rdims_t,
                result_attrs=rattrs_t,
                is_elemental=bool(tp.get("is_elemental")),
                return_length=rlen_t,
                result_char_len_expr=str(tp.get("result_char_len_expr") or ""),
                uses=tp_uses,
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
            is_abstract=source_scalar_bool(node, "is_abstract", False),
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


