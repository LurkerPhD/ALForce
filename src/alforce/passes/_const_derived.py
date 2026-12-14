"""Derived-type constant and transfer layout mixin for GuardConstEvaluator."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal

from alforce.hir.guards import Proof
from alforce.hir.semantic_builder import (
    CollectedDerivedTypeRecord,
    CollectedTypeMemberRecord,
    normalize_derived_type_spelling,
    source_array_subscripts,
    source_field,
    source_scalar_str,
    source_single_field,
)
from alforce.hir.semantic_values import (
    ConstArrayValue,
    EntityID,
    GuardID,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NodeID,
    OriginID,
    ScalarConstValue,
    ScopeID,
)
from alforce.hir.source_model import (
    SourceChild,
    SourceNode,
)
from alforce.kind_defaults import (
    KIND_DOUBLE,
)
from alforce.passes.solve_array_const import (
    MAX_CONST_ARRAY_ELEMENTS,
    _col_major_strides,
    _elem_byte_size,
    _prod,
    _unpack_scalar_bytes,
    coerce_const_for_decl,
    eval_const_array_subscript,
    eval_transfer_bytes_for_const,
)


from alforce.passes._const_helpers import (
    _ConstEvaluatorBase,
    CONST_VALUE,
    _ConstStruct,
    _ConstStructArray,
    bind_intrinsic_args,
    extract_call_actuals,
    intrinsic_category,
    make_intrinsic_type,
)

class _ConstDerivedMixin(_ConstEvaluatorBase):
    __slots__ = ()

    def _resolve_member_in_dt(
        self,
        dt_rec: CollectedDerivedTypeRecord,
        mem_low: str,
        active_guard: GuardID,
    ) -> tuple[CollectedDerivedTypeRecord, CollectedTypeMemberRecord] | None:
        comp = next((m for m in dt_rec.members if not m.is_procedure and m.name == mem_low), None)
        if comp is not None:
            return dt_rec, comp
        for _ag, anc_dt in self.builder.derived_type_ancestors(dt_rec.type_id, active_guard):
            comp = next((m for m in anc_dt.members if not m.is_procedure and m.name == mem_low), None)
            if comp is not None:
                return anc_dt, comp
        return None

    def _resolve_expr_derived_type(
        self,
        expr_nid: NodeID,
        scope_id: ScopeID,
        active_guard: GuardID,
    ) -> tuple[CollectedDerivedTypeRecord, ScopeID] | None:
        if not self.builder.has_source_node(expr_nid):
            return None
        node = self.builder.source_node(expr_nid)
        st = node.node_id.structural_path
        tag = str(st[1]) if len(st) > 1 else ""
        if tag in ("Identifier", "ArrayRef"):
            raw = (
                source_scalar_str(node, "name") or source_scalar_str(node, "base_name")
            ).strip().lower()
            if not raw and tag == "ArrayRef":
                ap = source_array_subscripts(node)
                if ap is not None and ap[0] is not None:
                    raw = ap[0].lower()
            if not raw:
                return None
            tarms = self.decls_by_key.get((scope_id, raw), ())
            dt_scope = scope_id
            if not tarms:
                res = self.builder.resolve_name_in_scope(scope_id, raw, active_guard)
                for rc in res.cases:
                    if self.arena.satisfiable(self.arena.and_(active_guard, rc.guard)) is not Proof.NO:
                        orig = rc.edge.original_name.lower() if rc.edge is not None else raw
                        tarms = tuple(
                            a
                            for a in self.builder.decl_arms_for_scope(rc.entity_id.scope).get(orig, ())
                            if a.entity_id == rc.entity_id
                        )
                        if tarms:
                            dt_scope = rc.entity_id.scope
                            break
            for arm in tarms:
                vt = normalize_derived_type_spelling(arm.var_type or "").lower()
                if vt.startswith(("type(", "class(")) and vt.endswith(")"):
                    inner = vt[vt.find("(") + 1 : vt.rfind(")")].strip()
                    rec = self.builder.resolve_derived_type_in_scope(dt_scope, inner, active_guard)
                    if rec is None:
                        rec = self.builder.resolve_derived_type_in_scope(scope_id, inner, active_guard)
                    if rec is not None:
                        return rec, dt_scope
            return None
        if tag == "FunctionCall":
            raw_fn = (
                source_scalar_str(node, "name") or source_scalar_str(node, "base_name")
            ).strip().lower()
            if raw_fn:
                dt_ctor = self.builder.resolve_derived_type_in_scope(scope_id, raw_fn, active_guard)
                if dt_ctor is not None:
                    return dt_ctor, scope_id
                if raw_fn == "transfer":
                    acts = extract_call_actuals(node)
                    if len(acts) >= 2:
                        return self._resolve_expr_derived_type(acts[1][1], scope_id, active_guard)
                if raw_fn in ("reshape", "transpose", "pack", "unpack", "cshift", "eoshift", "spread"):
                    acts = extract_call_actuals(node)
                    if acts:
                        return self._resolve_expr_derived_type(acts[0][1], scope_id, active_guard)
                if raw_fn == "merge":
                    acts = extract_call_actuals(node)
                    if acts:
                        return self._resolve_expr_derived_type(acts[0][1], scope_id, active_guard)
                tarms_f = self.decls_by_key.get((scope_id, raw_fn), ())
                for arm in tarms_f:
                    vt = normalize_derived_type_spelling(arm.var_type or "").lower()
                    if vt.startswith(("type(", "class(")) and vt.endswith(")"):
                        inner = vt[vt.find("(") + 1 : vt.rfind(")")].strip()
                        rec = self.builder.resolve_derived_type_in_scope(scope_id, inner, active_guard)
                        if rec is not None:
                            return rec, scope_id
            return None
        if tag in ("MemberAccess", "MemberArrayRef"):
            tgt = source_single_field(node, "target")
            mem = source_scalar_str(node, "member").strip().lower()
            if isinstance(tgt, SourceChild) and mem:
                base_pair = self._resolve_expr_derived_type(tgt.node_id, scope_id, active_guard)
                if base_pair is not None:
                    base_dt, _ = base_pair
                    res_m = self._resolve_member_in_dt(base_dt, mem, active_guard)
                    if res_m is not None:
                        owner_dt, comp = res_m
                        vt = normalize_derived_type_spelling(comp.var_type or "").lower()
                        if vt.startswith(("type(", "class(")) and vt.endswith(")"):
                            inner = vt[vt.find("(") + 1 : vt.rfind(")")].strip()
                            rec = self.builder.resolve_derived_type_in_scope(owner_dt.scope_id, inner, active_guard)
                            if rec is None:
                                rec = self.builder.resolve_derived_type_in_scope(scope_id, inner, active_guard)
                            if rec is not None:
                                return rec, owner_dt.scope_id
            return None
        return None

    def _member_intrinsic_type(
        self,
        comp: CollectedTypeMemberRecord,
        dt_scope: ScopeID,
        active_guard: GuardID,
    ) -> IntrinsicTypeExpr | None:
        cvt = (comp.var_type or "").strip().upper()
        if cvt == "DOUBLE":
            cvt = "DOUBLE PRECISION"
        if cvt not in (
            "INTEGER", "REAL", "DOUBLE PRECISION", "COMPLEX",
            "DOUBLE COMPLEX", "LOGICAL", "CHARACTER",
        ):
            return None
        ccat = intrinsic_category(cvt)
        ckw: int | None = None
        if cvt in ("DOUBLE PRECISION", "DOUBLE COMPLEX"):
            ckw = KIND_DOUBLE
        elif comp.kind_selector_node is not None:
            kvals = self.eval_const_under_guard(comp.kind_selector_node, dt_scope, active_guard)
            for _kg, kv, _kp in kvals:
                if isinstance(kv, int) and not isinstance(kv, bool):
                    ckw = kv
                    break
        elif comp.kind_name:
            nk = self.named_kind_cases(comp.kind_name, dt_scope, active_guard)
            if nk:
                ckw = nk[0][1]
        elif comp.kind_selector_token.isdigit():
            ckw = int(comp.kind_selector_token)
        elif comp.kind_value > 0:
            ckw = comp.kind_value
        if ccat is IntrinsicCategory.CHARACTER:
            clen: int | None = None
            if comp.char_len_deferred or comp.char_len_assumed:
                return None
            if comp.char_len_expr_node is not None:
                lvals = self.eval_const_under_guard(comp.char_len_expr_node, dt_scope, active_guard)
                for _lg, lv, _lp in lvals:
                    if isinstance(lv, int) and not isinstance(lv, bool):
                        clen = max(0, lv)
                        break
            elif comp.char_len_name:
                for c_guard, dep_eid in self._resolve_param_eids(dt_scope, comp.char_len_name, active_guard):
                    pv = self.builder.param_value(dep_eid)
                    if pv is None:
                        continue
                    first_pv = next(
                        (
                            pc.value for pc in pv.cases
                            if self.arena.satisfiable(self.arena.and_(c_guard, pc.guard)) is not Proof.NO
                            and isinstance(pc.value, int)
                            and not isinstance(pc.value, bool)
                        ),
                        None,
                    )
                    if first_pv is not None:
                        clen = max(0, first_pv)
                        break
            if clen is None:
                clen = max(0, comp.char_len_value) if comp.char_len_value > 0 else 1
            return make_intrinsic_type(ccat, ckw, clen)
        return make_intrinsic_type(ccat, ckw)

    def _dim_specs_const_shape(
        self,
        dim_specs: tuple[object, ...],
        scope_id: ScopeID,
        active_guard: GuardID,
    ) -> tuple[tuple[int, ...], tuple[int, ...]] | None:
        if not dim_specs:
            return (), ()
        exts: list[int] = []
        lbs: list[int] = []
        for ds in dim_specs:
            if getattr(ds, "form_hint", "") in ("assumed_shape", "deferred", "assumed_size", "assumed_rank"):
                return None
            lb = 1
            ln = getattr(ds, "lower_node", None)
            ls = getattr(ds, "lower_scalar", None)
            if ln is not None:
                lc = self.eval_const_under_guard(ln, scope_id, active_guard)
                if not lc or not isinstance(lc[0][1], int) or isinstance(lc[0][1], bool):
                    return None
                lb = lc[0][1]
            elif isinstance(ls, int) and not isinstance(ls, bool):
                lb = ls
            un = getattr(ds, "upper_node", None)
            us = getattr(ds, "upper_scalar", None)
            if un is not None:
                uc = self.eval_const_under_guard(un, scope_id, active_guard)
                if not uc or not isinstance(uc[0][1], int) or isinstance(uc[0][1], bool):
                    return None
                ub = uc[0][1]
            elif isinstance(us, int) and not isinstance(us, bool):
                ub = us
            else:
                return None
            ex = max(0, ub - lb + 1)
            exts.append(ex)
            lbs.append(1 if ex == 0 else lb)
        return tuple(exts), tuple(lbs)

    def _dt_static_layout(
        self,
        dt_rec: CollectedDerivedTypeRecord,
        active_guard: GuardID,
    ) -> tuple[
        list[
            tuple[
                CollectedDerivedTypeRecord,
                CollectedTypeMemberRecord,
                int,
                tuple[int, ...],
                tuple[int, ...],
                IntrinsicTypeExpr | CollectedDerivedTypeRecord,
                int,
                int,
            ]
        ],
        int,
        int,
    ] | None:
        eff_iw, eff_rw = self._scope_widths(dt_rec.scope_id)
        chain = [anc for _ag, anc in reversed(self.builder.derived_type_ancestors(dt_rec.type_id, active_guard))]
        chain.append(dt_rec)
        entries: list[
            tuple[
                CollectedDerivedTypeRecord,
                CollectedTypeMemberRecord,
                int,
                tuple[int, ...],
                tuple[int, ...],
                IntrinsicTypeExpr | CollectedDerivedTypeRecord,
                int,
                int,
            ]
        ] = []
        off = 0
        max_al = 1
        for rec in chain:
            for mem in rec.members:
                if mem.is_procedure:
                    continue
                if mem.is_allocatable or mem.is_pointer or mem.is_polymorphic:
                    return None
                m_shp = self._dim_specs_const_shape(mem.dim_specs, rec.scope_id, active_guard)
                if m_shp is None:
                    return None
                exts, lbs = m_shp
                cnt = _prod(exts) if exts else 1
                it = self._member_intrinsic_type(mem, rec.scope_id, active_guard)
                if it is not None:
                    el_sz = _elem_byte_size(it, eff_iw, eff_rw)
                    if el_sz is None:
                        return None
                    if it.category is IntrinsicCategory.CHARACTER:
                        el_al = 1
                    elif it.category is IntrinsicCategory.COMPLEX:
                        el_al = max(1, el_sz // 2)
                    else:
                        el_al = max(1, min(16, el_sz))
                    m_type: IntrinsicTypeExpr | CollectedDerivedTypeRecord = it
                else:
                    vt = normalize_derived_type_spelling(mem.var_type or "").lower()
                    if not (vt.startswith("type(") and vt.endswith(")")):
                        return None
                    sub_name = vt[5:-1].strip()
                    sub_dt = self.builder.resolve_derived_type_in_scope(rec.scope_id, sub_name, active_guard)
                    if sub_dt is None:
                        return None
                    sub_lay = self._dt_static_layout(sub_dt, active_guard)
                    if sub_lay is None:
                        return None
                    _, el_sz, el_al = sub_lay
                    m_type = sub_dt
                m_bytes = el_sz * cnt
                if m_bytes > 0:
                    off = ((off + el_al - 1) // el_al) * el_al
                    entries.append((rec, mem, off, exts, lbs, m_type, el_sz, m_bytes))
                    off += m_bytes
                    max_al = max(max_al, el_al)
                else:
                    entries.append((rec, mem, off, exts, lbs, m_type, el_sz, 0))
        total = 0 if off == 0 else ((off + max_al - 1) // max_al) * max_al
        return entries, total, max_al

    def _eval_operand_byte_size(
        self,
        node_id: NodeID,
        scope_id: ScopeID,
        active_guard: GuardID,
    ) -> list[tuple[GuardID, int, tuple[OriginID, ...]]]:
        eff_iw, eff_rw = self._scope_widths(scope_id)
        dt_pair = self._resolve_expr_derived_type(node_id, scope_id, active_guard)
        if dt_pair is not None:
            dt_rec, _ = dt_pair
            lay = self._dt_static_layout(dt_rec, active_guard)
            if lay is not None:
                return [(active_guard, lay[1], (dt_rec.origin,))]
            return []
        tcases = self.infer_expr_type_under_guard(node_id, scope_id, active_guard)
        out_sz: list[tuple[GuardID, int, tuple[OriginID, ...]]] = []
        for tg, tt, tp in tcases:
            esz = _elem_byte_size(tt, eff_iw, eff_rw)
            if esz is not None:
                out_sz.append((tg, esz, tp))
        return out_sz

    def _pack_const_struct_bytes(
        self,
        val: _ConstStruct | _ConstStructArray,
        eff_iw: int,
        eff_rw: int,
        active_guard: GuardID,
    ) -> bytes | None:
        if isinstance(val, _ConstStructArray):
            chunks: list[bytes] = []
            for el in val.elements:
                b = self._pack_const_struct_bytes(el, eff_iw, eff_rw, active_guard)
                if b is None:
                    return None
                chunks.append(b)
            return b"".join(chunks)
        lay = self._dt_static_layout(val.type_rec, active_guard)
        if lay is None:
            return None
        entries, total, _ = lay
        buf = bytearray(total)
        for _rec, mem, off, _exts, _lbs, m_type, _el_sz, m_bytes in entries:
            if m_bytes <= 0:
                continue
            fval = val.fields.get(mem.name)
            if fval is None:
                return None
            if isinstance(m_type, IntrinsicTypeExpr):
                if not isinstance(fval, (ConstArrayValue, int, float, Decimal, complex, bool, str)):
                    return None
                fb = eval_transfer_bytes_for_const(fval, m_type, eff_iw, eff_rw)
            else:
                if not isinstance(fval, (_ConstStruct, _ConstStructArray)):
                    return None
                fb = self._pack_const_struct_bytes(fval, eff_iw, eff_rw, active_guard)
            if fb is None:
                return None
            take = min(m_bytes, len(fb))
            buf[off : off + take] = fb[:take]
        return bytes(buf)

    def _unpack_const_struct_bytes(
        self,
        raw: bytes,
        dt_rec: CollectedDerivedTypeRecord,
        eff_iw: int,
        eff_rw: int,
        active_guard: GuardID,
    ) -> _ConstStruct | None:
        lay = self._dt_static_layout(dt_rec, active_guard)
        if lay is None:
            return None
        entries, total, _ = lay
        padded = raw.ljust(total, b"\x00")
        fields: dict[str, CONST_VALUE | _ConstStruct | _ConstStructArray] = {}
        for _rec, mem, off, exts, lbs, m_type, el_sz, m_bytes in entries:
            seg = padded[off : off + m_bytes]
            if isinstance(m_type, IntrinsicTypeExpr):
                if exts:
                    cnt = _prod(exts)
                    elems: list[ScalarConstValue] = []
                    for idx in range(cnt):
                        uv = _unpack_scalar_bytes(
                            seg[idx * el_sz : (idx + 1) * el_sz], m_type, eff_iw, eff_rw
                        )
                        if uv is None:
                            return None
                        elems.append(uv)
                    fields[mem.name] = ConstArrayValue(
                        shape=exts, elements=tuple(elems), lower_bounds=lbs
                    )
                else:
                    uv = _unpack_scalar_bytes(seg, m_type, eff_iw, eff_rw)
                    if uv is None:
                        return None
                    fields[mem.name] = uv
            else:
                if exts:
                    cnt = _prod(exts)
                    s_elems: list[_ConstStruct] = []
                    for idx in range(cnt):
                        us = self._unpack_const_struct_bytes(
                            seg[idx * el_sz : (idx + 1) * el_sz], m_type, eff_iw, eff_rw, active_guard
                        )
                        if us is None:
                            return None
                        s_elems.append(us)
                    fields[mem.name] = _ConstStructArray(
                        shape=exts, lower_bounds=lbs, elements=tuple(s_elems)
                    )
                else:
                    us = self._unpack_const_struct_bytes(seg, m_type, eff_iw, eff_rw, active_guard)
                    if us is None:
                        return None
                    fields[mem.name] = us
        return _ConstStruct(type_rec=dt_rec, fields=fields)

    def _eval_derived_ctor_item(
        self,
        item_id: NodeID,
        scope_id: ScopeID,
        active_guard: GuardID,
        local_env: Mapping[str, ScalarConstValue] | None,
        seen_eids: frozenset[EntityID],
    ) -> list[tuple[GuardID, tuple[_ConstStruct, ...], tuple[OriginID, ...]]]:
        dcases = self._eval_derived_const_under_guard(
            item_id, scope_id, active_guard, local_env=local_env, _seen_eids=seen_eids
        )
        out: list[tuple[GuardID, tuple[_ConstStruct, ...], tuple[OriginID, ...]]] = []
        for dg, dv, dp in dcases:
            if isinstance(dv, _ConstStructArray):
                out.append((dg, dv.elements, dp))
            else:
                out.append((dg, (dv,), dp))
        return out

    def _eval_derived_const_under_guard(
        self,
        node_id: NodeID,
        scope_id: ScopeID,
        active_guard: GuardID,
        *,
        local_env: Mapping[str, ScalarConstValue] | None = None,
        _seen_eids: frozenset[EntityID] = frozenset(),
    ) -> list[tuple[GuardID, _ConstStruct | _ConstStructArray, tuple[OriginID, ...]]]:
        if self.arena.satisfiable(active_guard) is Proof.NO or not self.builder.has_source_node(node_id):
            return []
        node = self.builder.source_node(node_id)
        st = node.node_id.structural_path
        tag = str(st[1]) if len(st) > 1 else ""
        if tag == "Identifier":
            raw = (source_scalar_str(node, "name") or source_scalar_str(node, "base_name")).strip().lower()
            arms = self.decls_by_key.get((scope_id, raw), ())
            if not arms:
                res = self.builder.resolve_name_in_scope(scope_id, raw, active_guard)
                for rc in res.cases:
                    if rc.entity_id not in _seen_eids:
                        ext_n = self.builder.entity_name(rc.entity_id).lower()
                        arms = self.decls_by_key.get((rc.entity_id.scope, ext_n), ())
                        if arms:
                            break
            out_id: list[tuple[GuardID, _ConstStruct | _ConstStructArray, tuple[OriginID, ...]]] = []
            for arm in arms:
                if not arm.is_parameter or arm.initializer_node is None or arm.entity_id in _seen_eids:
                    continue
                if not normalize_derived_type_spelling(arm.var_type or "").upper().startswith("TYPE("):
                    continue
                ckey = (arm.entity_id, active_guard, arm.scope_id)
                cached = self._derived_const_cache.get(ckey)
                if cached is None:
                    ig = self.arena.and_(active_guard, arm.guard)
                    if self.arena.satisfiable(ig) is Proof.NO:
                        continue
                    inits = self._eval_derived_const_under_guard(
                        arm.initializer_node,
                        arm.scope_id,
                        ig,
                        local_env=local_env,
                        _seen_eids=_seen_eids | {arm.entity_id},
                    )
                    shp_opt = self._dim_specs_const_shape(arm.dim_specs, arm.scope_id, ig)
                    cached_arms: list[tuple[GuardID, _ConstStruct | _ConstStructArray, tuple[OriginID, ...]]] = []
                    for cg, cval, cp in inits:
                        if not arm.dim_specs:
                            if isinstance(cval, _ConstStruct):
                                cached_arms.append((cg, cval, (*cp, arm.origin)))
                        elif shp_opt is not None:
                            shp_t, lbs_t = shp_opt
                            tot_t = _prod(shp_t)
                            if isinstance(cval, _ConstStruct):
                                cached_arms.append((
                                    cg,
                                    _ConstStructArray(
                                        shape=shp_t,
                                        lower_bounds=lbs_t,
                                        elements=(cval,) * tot_t,
                                    ),
                                    (*cp, arm.origin),
                                ))
                            elif isinstance(cval, _ConstStructArray) and cval.shape == shp_t:
                                cached_arms.append((
                                    cg,
                                    _ConstStructArray(
                                        shape=shp_t,
                                        lower_bounds=lbs_t,
                                        elements=cval.elements,
                                    ),
                                    (*cp, arm.origin),
                                ))
                        elif any(getattr(ds, "form_hint", "") == "assumed_size" for ds in arm.dim_specs):
                            if isinstance(cval, _ConstStructArray):
                                cached_arms.append((cg, cval, (*cp, arm.origin)))
                    self._derived_const_cache[ckey] = cached_arms
                    cached = cached_arms
                for cg, cv, cp in cached:
                    ig2 = self.arena.and_(active_guard, cg)
                    if self.arena.satisfiable(ig2) is not Proof.NO:
                        out_id.append((ig2, cv, (*cp, node.origin)))
            return out_id

        if tag == "ArrayConstructor":
            combos: list[tuple[GuardID, list[_ConstStruct], tuple[OriginID, ...]]] = [
                (active_guard, [], (node.origin,))
            ]
            for val_item in source_field(node, "values"):
                if not isinstance(val_item, SourceChild):
                    continue
                nxt: list[tuple[GuardID, list[_ConstStruct], tuple[OriginID, ...]]] = []
                for cg, elems, cp in combos:
                    for ig, i_elems, ip in self._eval_derived_ctor_item(
                        val_item.node_id, scope_id, cg, local_env, _seen_eids
                    ):
                        mg = self.arena.and_(cg, ig)
                        if self.arena.satisfiable(mg) is not Proof.NO:
                            if len(elems) + len(i_elems) <= MAX_CONST_ARRAY_ELEMENTS:
                                nxt.append((mg, [*elems, *i_elems], (*cp, *ip)))
                combos = nxt
                if not combos:
                    return []
            return [
                (cg, _ConstStructArray(shape=(len(els),), lower_bounds=(1,), elements=tuple(els)), cp)
                for cg, els, cp in combos
            ]

        if tag in ("ArrayRef", "FunctionCall"):
            raw_fn = (source_scalar_str(node, "name") or source_scalar_str(node, "base_name")).strip()
            low_fn = raw_fn.lower()
            actuals = extract_call_actuals(node) if tag == "FunctionCall" else []
            if tag == "FunctionCall" and low_fn:
                dt_ctor = self.builder.resolve_derived_type_in_scope(scope_id, low_fn, active_guard)
                if dt_ctor is not None:
                    chain = [
                        anc
                        for _ag, anc in reversed(
                            self.builder.derived_type_ancestors(dt_ctor.type_id, active_guard)
                        )
                    ]
                    chain.append(dt_ctor)
                    flat_mems = [
                        (rec, mem)
                        for rec in chain
                        for mem in rec.members
                        if not mem.is_procedure
                    ]
                    kw_map = {kw: nid for kw, nid in actuals if kw is not None}
                    pos_list = [nid for kw, nid in actuals if kw is None]
                    pos_idx = 0
                    states: list[
                        tuple[
                            GuardID,
                            dict[str, CONST_VALUE | _ConstStruct | _ConstStructArray],
                            tuple[OriginID, ...],
                        ]
                    ] = [(active_guard, {}, (node.origin,))]
                    for owner_rec, mem in flat_mems:
                        arg_nid: NodeID | None = kw_map.get(mem.name)
                        eval_scope = scope_id
                        if arg_nid is None and pos_idx < len(pos_list):
                            arg_nid = pos_list[pos_idx]
                            pos_idx += 1
                        if arg_nid is None and mem.initializer_node is not None:
                            arg_nid = mem.initializer_node
                            eval_scope = owner_rec.scope_id
                        if arg_nid is None:
                            return []
                        m_shp = self._dim_specs_const_shape(mem.dim_specs, owner_rec.scope_id, active_guard)
                        if m_shp is None:
                            return []
                        m_exts, m_lbs = m_shp
                        it = self._member_intrinsic_type(mem, owner_rec.scope_id, active_guard)
                        nxt_states: list[
                            tuple[
                                GuardID,
                                dict[str, CONST_VALUE | _ConstStruct | _ConstStructArray],
                                tuple[OriginID, ...],
                            ]
                        ] = []
                        if it is not None:
                            vcases = self.eval_const_under_guard(
                                arg_nid, eval_scope, active_guard, local_env=local_env
                            )
                            for sg, sfields, sp in states:
                                for vg, vv, vp in vcases:
                                    ig = self.arena.and_(sg, vg)
                                    if self.arena.satisfiable(ig) is Proof.NO:
                                        continue
                                    coerced = coerce_const_for_decl(
                                        vv, it, m_exts if m_exts else None, m_lbs
                                    )
                                    if coerced is None:
                                        continue
                                    nf = dict(sfields)
                                    nf[mem.name] = coerced
                                    nxt_states.append((ig, nf, (*sp, *vp)))
                        else:
                            dcases = self._eval_derived_const_under_guard(
                                arg_nid,
                                eval_scope,
                                active_guard,
                                local_env=local_env,
                                _seen_eids=_seen_eids,
                            )
                            for sg, sfields, sp in states:
                                for vg, d_vv, vp in dcases:
                                    ig = self.arena.and_(sg, vg)
                                    if self.arena.satisfiable(ig) is Proof.NO:
                                        continue
                                    fval: _ConstStruct | _ConstStructArray
                                    if m_exts:
                                        if isinstance(d_vv, _ConstStruct):
                                            fval = _ConstStructArray(
                                                shape=m_exts,
                                                lower_bounds=m_lbs,
                                                elements=(d_vv,) * _prod(m_exts),
                                            )
                                        elif isinstance(d_vv, _ConstStructArray) and d_vv.shape == m_exts:
                                            fval = _ConstStructArray(
                                                shape=m_exts,
                                                lower_bounds=m_lbs,
                                                elements=d_vv.elements,
                                            )
                                        else:
                                            continue
                                    else:
                                        if not isinstance(d_vv, _ConstStruct):
                                            continue
                                        fval = d_vv
                                    nf = dict(sfields)
                                    nf[mem.name] = fval
                                    nxt_states.append((ig, nf, (*sp, *vp)))
                        states = nxt_states
                        if not states:
                            return []
                    return [
                        (sg, _ConstStruct(type_rec=dt_ctor, fields=sfields), sp)
                        for sg, sfields, sp in states
                    ]
                if low_fn == "transfer":
                    eff_iw, eff_rw = self._scope_widths(scope_id)
                    bound_trf, _ = bind_intrinsic_args(actuals, ("source", "mold", "size"))
                    if "source" not in bound_trf or "mold" not in bound_trf:
                        return []
                    mold_pair = self._resolve_expr_derived_type(bound_trf["mold"], scope_id, active_guard)
                    if mold_pair is None:
                        return []
                    mold_dt, _ = mold_pair
                    lay = self._dt_static_layout(mold_dt, active_guard)
                    if lay is None:
                        return []
                    eb_sz = lay[1]
                    src_rb: list[tuple[GuardID, bytes, tuple[OriginID, ...]]] = []
                    for ig, iv, ip in self.eval_const_under_guard(
                        bound_trf["source"], scope_id, active_guard, local_env=local_env
                    ):
                        s_tc = self.infer_expr_type_under_guard(bound_trf["source"], scope_id, ig)
                        packed = eval_transfer_bytes_for_const(iv, s_tc[0][1] if s_tc else None, eff_iw, eff_rw)
                        if packed is not None:
                            src_rb.append((ig, packed, ip))
                    if not src_rb:
                        for dg, dv, dp in self._eval_derived_const_under_guard(
                            bound_trf["source"], scope_id, active_guard, local_env=local_env, _seen_eids=_seen_eids
                        ):
                            packed = self._pack_const_struct_bytes(dv, eff_iw, eff_rw, dg)
                            if packed is not None:
                                src_rb.append((dg, packed, dp))
                    if not src_rb:
                        return []
                    sz_cases: list[tuple[GuardID, int | None, tuple[OriginID, ...]]] = (
                        [
                            (sg, sv, sp)
                            for sg, sv, sp in self.eval_const_under_guard(
                                bound_trf["size"], scope_id, active_guard, local_env=local_env
                            )
                            if isinstance(sv, int) and not isinstance(sv, bool)
                        ]
                        if "size" in bound_trf
                        else [(active_guard, None, ())]
                    )
                    mold_sc = self._eval_entity_shape_cases(bound_trf["mold"], scope_id, active_guard)
                    mold_rk = len(mold_sc[0][1]) if mold_sc else 0
                    out_dt_trf: list[tuple[GuardID, _ConstStruct | _ConstStructArray, tuple[OriginID, ...]]] = []
                    for rg, rbytes, rprov in src_rb:
                        for sg, sz_v, sprov in sz_cases:
                            cg = self.arena.and_(rg, sg)
                            if self.arena.satisfiable(cg) is Proof.NO:
                                continue
                            if sz_v is None and mold_rk == 0:
                                us = self._unpack_const_struct_bytes(
                                    rbytes, mold_dt, eff_iw, eff_rw, cg
                                )
                                if us is not None:
                                    out_dt_trf.append((cg, us, (*rprov, *sprov, node.origin)))
                            elif eb_sz > 0:
                                cnt = (
                                    max(0, sz_v)
                                    if sz_v is not None
                                    else ((len(rbytes) + eb_sz - 1) // eb_sz if rbytes else 0)
                                )
                                if cnt <= MAX_CONST_ARRAY_ELEMENTS:
                                    s_els: list[_ConstStruct] = []
                                    ok_u = True
                                    for idx in range(cnt):
                                        us = self._unpack_const_struct_bytes(
                                            rbytes[idx * eb_sz : (idx + 1) * eb_sz],
                                            mold_dt,
                                            eff_iw,
                                            eff_rw,
                                            cg,
                                        )
                                        if us is None:
                                            ok_u = False
                                            break
                                        s_els.append(us)
                                    if ok_u:
                                        out_dt_trf.append((
                                            cg,
                                            _ConstStructArray(
                                                shape=(cnt,),
                                                lower_bounds=(1,),
                                                elements=tuple(s_els),
                                            ),
                                            (*rprov, *sprov, node.origin),
                                        ))
                    return out_dt_trf
            if tag == "ArrayRef":
                ap = source_array_subscripts(node)
                if ap is None or ap[0] is None:
                    return []
                base_name = ap[0].lower()
                raw_specs = tuple(
                    (s.is_range, s.expr_node, s.lower_node, s.upper_node, s.step_node)
                    for s in ap[1]
                )
            else:
                base_name = low_fn
                raw_specs = tuple((False, aid, None, None, None) for _kw, aid in actuals)
            if not base_name:
                return []
            base_arrs: list[tuple[GuardID, _ConstStructArray, tuple[OriginID, ...]]] = []
            for p_arm in self.decls_by_key.get((scope_id, base_name), ()):
                if not p_arm.is_parameter or p_arm.initializer_node is None or p_arm.entity_id in _seen_eids:
                    continue
                if not normalize_derived_type_spelling(p_arm.var_type or "").upper().startswith("TYPE("):
                    continue
                p_vals = self._eval_derived_const_under_guard(
                    node_id_dummy := p_arm.initializer_node,
                    p_arm.scope_id,
                    self.arena.and_(active_guard, p_arm.guard),
                    local_env=local_env,
                    _seen_eids=_seen_eids | {p_arm.entity_id},
                )
                _ = node_id_dummy
                p_shp_opt = self._dim_specs_const_shape(p_arm.dim_specs, p_arm.scope_id, active_guard)
                for pg, pv, pp in p_vals:
                    if p_shp_opt is not None:
                        p_exts, p_lbs = p_shp_opt
                        if isinstance(pv, _ConstStruct) and p_exts:
                            base_arrs.append((
                                pg,
                                _ConstStructArray(shape=p_exts, lower_bounds=p_lbs, elements=(pv,) * _prod(p_exts)),
                                pp,
                            ))
                        elif isinstance(pv, _ConstStructArray) and pv.shape == p_exts:
                            base_arrs.append((
                                pg,
                                _ConstStructArray(shape=p_exts, lower_bounds=p_lbs, elements=pv.elements),
                                pp,
                            ))
                    elif isinstance(pv, _ConstStructArray):
                        base_arrs.append((pg, pv, pp))
            if not base_arrs:
                return []
            out_dsub: list[tuple[GuardID, _ConstStruct | _ConstStructArray, tuple[OriginID, ...]]] = []
            for ig, sa, ap_prov in base_arrs:
                rank = len(sa.shape)
                if len(raw_specs) != rank or not all(not sp[0] and sp[1] is not None for sp in raw_specs):
                    continue
                idx_nodes = tuple(sp[1] for sp in raw_specs if sp[1] is not None)
                lbs_s = sa.lower_bounds if len(sa.lower_bounds) == rank else (1,) * rank
                ubs_s = tuple(lb + ex - 1 for lb, ex in zip(lbs_s, sa.shape))
                strides_s = _col_major_strides(sa.shape)
                for cg, idx_vals, cp in self._cross_eval(idx_nodes, scope_id, ig, local_env=local_env):
                    if any(not isinstance(v, int) or isinstance(v, bool) for v in idx_vals):
                        continue
                    flat = 0
                    ok_b = True
                    for d_i, iv in enumerate(idx_vals):
                        assert isinstance(iv, int)
                        if sa.shape[d_i] <= 0 or not (lbs_s[d_i] <= iv <= ubs_s[d_i]):
                            ok_b = False
                            break
                        flat += (iv - lbs_s[d_i]) * strides_s[d_i]
                    if ok_b:
                        out_dsub.append((cg, sa.elements[flat], (*ap_prov, *cp, node.origin)))
            return out_dsub
        return []

    def _eval_member_const_under_guard(
        self,
        node: SourceNode,
        tag: str,
        scope_id: ScopeID,
        active_guard: GuardID,
        *,
        local_env: Mapping[str, ScalarConstValue] | None = None,
    ) -> list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]]:
        tgt = source_single_field(node, "target")
        mem = source_scalar_str(node, "member").strip().lower()
        if not isinstance(tgt, SourceChild) or not mem:
            return []
        dcases = self._eval_derived_const_under_guard(
            tgt.node_id, scope_id, active_guard, local_env=local_env
        )
        out_m: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
        for dg, dv, dp in dcases:
            if isinstance(dv, _ConstStruct):
                if mem not in dv.fields:
                    continue
                fv = dv.fields[mem]
                if not isinstance(fv, (ConstArrayValue, int, float, Decimal, complex, bool, str)):
                    continue
                if tag == "MemberArrayRef" and isinstance(fv, ConstArrayValue):
                    idx_nids = [
                        it.node_id
                        for it in source_field(node, "indices")
                        if isinstance(it, SourceChild)
                    ]
                    if len(idx_nids) != len(fv.shape):
                        continue
                    for cg, ivs, cp in self._cross_eval(tuple(idx_nids), scope_id, dg, local_env=local_env):
                        if any(not isinstance(v, int) or isinstance(v, bool) for v in ivs):
                            continue
                        specs_m = tuple(int(v) for v in ivs if isinstance(v, int))
                        sub_v = eval_const_array_subscript(fv, specs_m)
                        if sub_v is not None:
                            out_m.append((cg, sub_v, (*dp, *cp, node.origin)))
                else:
                    out_m.append((dg, fv, (*dp, node.origin)))
            elif isinstance(dv, _ConstStructArray) and tag == "MemberAccess":
                vals_f: list[ScalarConstValue] = []
                ok_all = True
                for el in dv.elements:
                    f_el = el.fields.get(mem)
                    if not isinstance(f_el, (int, float, Decimal, complex, bool, str)):
                        ok_all = False
                        break
                    vals_f.append(f_el)
                if ok_all:
                    out_m.append((
                        dg,
                        ConstArrayValue(
                            shape=dv.shape,
                            elements=tuple(vals_f),
                            lower_bounds=dv.lower_bounds,
                        ),
                        (*dp, node.origin),
                    ))
        return out_m
