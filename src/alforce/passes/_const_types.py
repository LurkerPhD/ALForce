"""Type and kind inference mixin for GuardConstEvaluator."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from alforce.hir.guards import Proof
from alforce.hir.semantic_builder import (
    CollectedDeclArm,
    CollectedEntryRecord,
    CollectedInterfaceProcedure,
    CollectedUnitRecord,
    interface_type_str_to_expr,
    source_array_subscripts,
    source_field,
    source_implied_do_all_parts,
    source_scalar_int,
    source_scalar_str,
    source_single_field,
    source_substring_parts,
)
from alforce.hir.semantic_plans import ShapeSpec
from alforce.hir.semantic_values import (
    AssumedCharacterLength,
    ConstArrayValue,
    DefaultKind,
    DeferredCharacterLength,
    DerivedTypeExpr,
    EntityID,
    ExplicitKind,
    GuardID,
    IntegerLiteral,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NodeID,
    OriginID,
    ScopeID,
    TypeExpr,
)
from alforce.hir.source_model import (
    SourceChild,
    SourceChoice,
    SourceLiteralKindForm,
    SourceLiteralKindSite,
    SourceLiteralKindSyntax,
    SourceNameSyntax,
    SourceNode,
    SourceSequenceValue,
    SourceTypeSelectorSyntax,
)
from alforce.intrinsics import (
    ARRAY_TRANSFORM_DUMMY_NAMES,
    FORTRAN_INTRINSIC_TO_C,
    intrinsic_module_kind,
)
from alforce.kind_defaults import (
    KIND_DOUBLE,
)


from alforce.passes._const_helpers import (
    _ConstEvaluatorBase,
    bind_intrinsic_args,
    char_len_value,
    effective_width,
    eval_literal_value,
    extract_call_actuals,
    intrinsic_category,
    make_intrinsic_type,
    promote_numeric,
)

class _ConstTypesMixin(_ConstEvaluatorBase):
    __slots__ = ()

    def _scope_widths(self, scope_id: ScopeID) -> tuple[int, int]:
        opts = self.builder.file_compile_options(scope_id.file_id)
        return opts.int_width, opts.real_width

    def _resolve_param_eids(
        self, scope_id: ScopeID, low: str, active_guard: GuardID
    ) -> list[tuple[GuardID, EntityID]]:
        resolved = self.builder.resolve_name_in_scope(scope_id, low, active_guard)
        return [(c.guard, c.entity_id) for c in resolved.cases]

    def named_kind_cases(
        self, kname: str, scope_id: ScopeID, active_guard: GuardID
    ) -> list[tuple[GuardID, int, tuple[OriginID, ...]]]:
        low = kname.strip().lower()
        out_nk: list[tuple[GuardID, int, tuple[OriginID, ...]]] = []
        for c_guard, dep_eid in self._resolve_param_eids(scope_id, low, active_guard):
            spec = self.builder.intrinsic_module_entity(dep_eid)
            if spec is not None and spec.is_width_only and isinstance(spec.const_value, int) and not isinstance(spec.const_value, bool):
                out_nk.append((c_guard, spec.const_value, ()))
                continue
            pv = self.builder.param_value(dep_eid)
            if pv is not None:
                for case in pv.cases:
                    inter = self.arena.and_(c_guard, case.guard)
                    if (
                        self.arena.satisfiable(inter) is not Proof.NO
                        and isinstance(case.value, int)
                        and not isinstance(case.value, bool)
                    ):
                        out_nk.append((inter, case.value, case.provenance))
                continue
            spec = self.builder.intrinsic_module_entity(dep_eid)
            if spec is not None and spec.kind_category == "kind_param" and isinstance(spec.const_value, int) and not isinstance(spec.const_value, bool):
                out_nk.append((c_guard, spec.const_value, ()))
        if out_nk:
            return out_nk
        mod_k = intrinsic_module_kind(low)
        if mod_k is not None:
            return [(active_guard, mod_k, ())]
        return []

    def literal_kind_cases(
        self, node: SourceNode, scope_id: ScopeID, active_guard: GuardID
    ) -> list[tuple[GuardID, int | None, tuple[OriginID, ...]]]:
        lit_type = source_scalar_str(node, "lit_type").strip().upper()
        kind_syn = source_single_field(node, "kind_syntax")
        if (
            not isinstance(kind_syn, SourceLiteralKindSyntax)
            or kind_syn.form is SourceLiteralKindForm.NONE
        ) and lit_type in ("CHARACTER", "STRING"):
            kind_syn = source_single_field(node, "character_kind_prefix")
        if isinstance(kind_syn, SourceLiteralKindSyntax):
            if kind_syn.form is SourceLiteralKindForm.NUMERIC:
                digits = (
                    kind_syn.spelling[1:]
                    if kind_syn.site is SourceLiteralKindSite.SUFFIX
                    else kind_syn.spelling[:-1]
                )
                if digits.isdigit():
                    return [(active_guard, int(digits), (node.origin,))]
            elif (
                kind_syn.form is SourceLiteralKindForm.NAMED
                and isinstance(kind_syn.name, SourceNameSyntax)
            ):
                nk = self.named_kind_cases(kind_syn.name.spelling, scope_id, active_guard)
                return [(g, v, (*p, node.origin)) for g, v, p in nk]
        if lit_type in ("DOUBLE", "DOUBLE PRECISION", "DOUBLE_COMPLEX"):
            return [(active_guard, KIND_DOUBLE, (node.origin,))]
        if lit_type == "COMPLEX":
            comp_nodes = [
                it.node_id for it in source_field(node, "value") if isinstance(it, SourceChild)
            ]
            if len(comp_nodes) == 2:
                eff_iw, eff_rw = self._scope_widths(scope_id)
                t0 = self.infer_expr_type_under_guard(comp_nodes[0], scope_id, active_guard)
                t1 = self.infer_expr_type_under_guard(comp_nodes[1], scope_id, active_guard)
                out_c: list[tuple[GuardID, int | None, tuple[OriginID, ...]]] = []
                for g0, ty0, p0 in t0:
                    for g1, ty1, p1 in t1:
                        inter = self.arena.and_(g0, g1)
                        if self.arena.satisfiable(inter) is Proof.NO:
                            continue
                        w0 = (
                            effective_width(ty0, eff_iw, eff_rw)
                            if ty0.category is IntrinsicCategory.REAL
                            else eff_rw
                        )
                        w1 = (
                            effective_width(ty1, eff_iw, eff_rw)
                            if ty1.category is IntrinsicCategory.REAL
                            else eff_rw
                        )
                        is_def = (
                            (ty0.category is IntrinsicCategory.INTEGER or isinstance(ty0.kind, DefaultKind))
                            and (ty1.category is IntrinsicCategory.INTEGER or isinstance(ty1.kind, DefaultKind))
                        )
                        out_c.append((inter, None if is_def else max(w0, w1), (*p0, *p1, node.origin)))
                return out_c
        return [(active_guard, None, (node.origin,))]

    def resolve_arm_kind_cases(
        self, arm: CollectedDeclArm, scope_id: ScopeID, active_guard: GuardID
    ) -> list[tuple[GuardID, int | None, tuple[OriginID, ...]]]:
        inter = self.arena.and_(active_guard, arm.guard)
        if self.arena.satisfiable(inter) is Proof.NO:
            return []
        if arm.var_type in ("DOUBLE PRECISION", "DOUBLE COMPLEX"):
            return [(inter, KIND_DOUBLE, (arm.origin,))]
        if arm.kind_selector_node is not None:
            kvals = self.eval_const_under_guard(arm.kind_selector_node, scope_id, inter)
            out_ak: list[tuple[GuardID, int | None, tuple[OriginID, ...]]] = []
            for kg, kv, kprov in kvals:
                if isinstance(kv, int) and not isinstance(kv, bool):
                    out_ak.append((kg, kv, (*kprov, arm.origin)))
            return out_ak
        if arm.kind_name:
            nk = self.named_kind_cases(arm.kind_name, scope_id, inter)
            return [(kg, kv, (*kprov, arm.origin)) for kg, kv, kprov in nk]
        if arm.kind_selector_token.isdigit():
            return [(inter, int(arm.kind_selector_token), (arm.origin,))]
        if arm.kind_value > 0:
            return [(inter, arm.kind_value, (arm.origin,))]
        return [(inter, None, (arm.origin,))]

    def resolve_arm_char_len_cases(
        self,
        arm: CollectedDeclArm,
        scope_id: ScopeID,
        active_guard: GuardID,
        *,
        local_types: Mapping[str, IntrinsicTypeExpr] | None = None,
    ) -> list[tuple[GuardID, int, tuple[OriginID, ...]]]:
        inter = self.arena.and_(active_guard, arm.guard)
        if self.arena.satisfiable(inter) is Proof.NO:
            return []
        if arm.char_len_deferred:
            return []
        if arm.char_len_is_assumed:
            pv = self.builder.param_value(arm.entity_id)
            if pv is None:
                return []
            out_al: list[tuple[GuardID, int, tuple[OriginID, ...]]] = []
            for pc in pv.cases:
                ig = self.arena.and_(inter, pc.guard)
                if self.arena.satisfiable(ig) is Proof.NO:
                    continue
                if isinstance(pc.value, str):
                    out_al.append((ig, len(pc.value), (*pc.provenance, arm.origin)))
                elif isinstance(pc.value, ConstArrayValue):
                    if pc.value.elements and isinstance(pc.value.elements[0], str):
                        out_al.append((ig, len(pc.value.elements[0]), (*pc.provenance, arm.origin)))
                    elif arm.initializer_node is not None:
                        inits = self.infer_expr_type_under_guard(
                            arm.initializer_node, scope_id, ig, local_types=local_types
                        )
                        clen_i = next(
                            (char_len_value(it) for _g, it, _p in inits if it.category is IntrinsicCategory.CHARACTER),
                            None,
                        )
                        out_al.append((ig, max(0, clen_i) if clen_i is not None else 0, (*pc.provenance, arm.origin)))
            return out_al
        if arm.char_len_expr_node is not None:
            lvals = self.eval_const_under_guard(
                arm.char_len_expr_node, scope_id, inter, local_types=local_types
            )
            out_el: list[tuple[GuardID, int, tuple[OriginID, ...]]] = []
            for lg, lv, lprov in lvals:
                if isinstance(lv, int) and not isinstance(lv, bool):
                    out_el.append((lg, max(0, lv), (*lprov, arm.origin)))
            return out_el
        if arm.char_len_name:
            if arm.char_len_inquiry:
                t_arms = self.decls_by_key.get((scope_id, arm.char_len_name), ())
                out_il: list[tuple[GuardID, int, tuple[OriginID, ...]]] = []
                for ta in t_arms:
                    for tg, tl, tprov in self.resolve_arm_char_len_cases(
                        ta, scope_id, inter, local_types=local_types
                    ):
                        out_il.append((tg, tl, (*tprov, arm.origin)))
                return out_il
            out_nl: list[tuple[GuardID, int, tuple[OriginID, ...]]] = []
            for c_guard, dep_eid in self._resolve_param_eids(scope_id, arm.char_len_name, inter):
                pv = self.builder.param_value(dep_eid)
                if pv is None:
                    continue
                for pc in pv.cases:
                    ig = self.arena.and_(c_guard, pc.guard)
                    if (
                        self.arena.satisfiable(ig) is not Proof.NO
                        and isinstance(pc.value, int)
                        and not isinstance(pc.value, bool)
                    ):
                        out_nl.append((ig, max(0, pc.value), (*pc.provenance, arm.origin)))
            return out_nl
        if arm.char_len_value > 0:
            return [(inter, arm.char_len_value, (arm.origin,))]
        return [(inter, 1, (arm.origin,))]

    def resolve_type_spec_under_guard(
        self, type_spec_id: NodeID, scope_id: ScopeID, active_guard: GuardID
    ) -> list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]]:
        if not self.builder.has_source_node(type_spec_id):
            return []
        ts_node = self.builder.source_node(type_spec_id)
        vt = (
            source_scalar_str(ts_node, "var_type")
            or source_scalar_str(ts_node, "category")
        ).strip().upper()
        if not vt or source_scalar_str(ts_node, "derived_name").strip() or vt not in (
            "INTEGER",
            "REAL",
            "DOUBLE PRECISION",
            "DOUBLE",
            "COMPLEX",
            "DOUBLE COMPLEX",
            "DOUBLE_COMPLEX",
            "CHARACTER",
            "STRING",
            "HOLLERITH",
            "LOGICAL",
        ):
            return []
        cat = intrinsic_category(vt)
        k_val = source_scalar_int(ts_node, "kind", 0) or source_scalar_int(ts_node, "kind_value", 0)
        k_name = source_scalar_str(ts_node, "kind_name").strip().lower()
        k_sel = source_single_field(ts_node, "kind_selector")
        k_cases: list[tuple[GuardID, int | None, tuple[OriginID, ...]]]
        if vt in ("DOUBLE PRECISION", "DOUBLE COMPLEX"):
            k_cases = [(active_guard, KIND_DOUBLE, (ts_node.origin,))]
        elif isinstance(k_sel, SourceTypeSelectorSyntax) and isinstance(k_sel.expression, SourceChild):
            kvals = self.eval_const_under_guard(k_sel.expression.node_id, scope_id, active_guard)
            k_cases = [
                (kg, kv, (*kp, ts_node.origin))
                for kg, kv, kp in kvals
                if isinstance(kv, int) and not isinstance(kv, bool)
            ]
        elif k_name:
            k_cases = [
                (kg, kv, (*kp, ts_node.origin))
                for kg, kv, kp in self.named_kind_cases(k_name, scope_id, active_guard)
            ]
        elif k_val > 0:
            k_cases = [(active_guard, k_val, (ts_node.origin,))]
        else:
            k_cases = [(active_guard, None, (ts_node.origin,))]

        if cat is not IntrinsicCategory.CHARACTER:
            return [(kg, make_intrinsic_type(cat, kw), kp) for kg, kw, kp in k_cases]

        ls_field = source_single_field(ts_node, "length_selector")
        if isinstance(ls_field, SourceTypeSelectorSyntax):
            ls_expr = ls_field.expression
            len_part = (
                ls_expr.items[0]
                if isinstance(ls_expr, SourceSequenceValue) and ls_expr.items
                else ls_expr
            )
            if isinstance(len_part, SourceChild):
                lvals = self.eval_const_under_guard(len_part.node_id, scope_id, active_guard)
                out_ch: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
                for kg, kw, kp in k_cases:
                    for lg, lv, lp in lvals:
                        if isinstance(lv, int) and not isinstance(lv, bool):
                            ig = self.arena.and_(kg, lg)
                            if self.arena.satisfiable(ig) is not Proof.NO:
                                out_ch.append((
                                    ig,
                                    make_intrinsic_type(cat, kw, max(0, lv)),
                                    (*kp, *lp),
                                ))
                if out_ch:
                    return out_ch
                from alforce.hir.semantic_values import SpecificationCharacterLength

                return [
                    (
                        kg,
                        IntrinsicTypeExpr(
                            category=cat,
                            kind=ExplicitKind(IntegerLiteral(kw, DefaultKind()))
                            if kw is not None and kw > 0
                            else DefaultKind(),
                            character_length=SpecificationCharacterLength(len_part.node_id),
                        ),
                        (*kp, ts_node.origin),
                    )
                    for kg, kw, kp in k_cases
                ]
        l_static = source_scalar_int(ts_node, "length", 0)
        return [
            (kg, make_intrinsic_type(cat, kw, l_static if l_static > 0 else None), kp)
            for kg, kw, kp in k_cases
        ]

    def _entity_is_array(self, scope_id: ScopeID, low_name: str, guard: GuardID) -> bool:
        arms = self.decls_by_key.get((scope_id, low_name), ())
        if arms:
            eid = arms[0].entity_id
            shp = self.entity_shapes.get(eid)
            if shp is not None:
                return any(
                    isinstance(c.value, ShapeSpec)
                    and self.arena.satisfiable(self.arena.and_(guard, c.guard)) is not Proof.NO
                    for c in shp.cases
                )
            return any(bool(a.dim_specs) for a in arms)
        resolved = self.builder.resolve_name_in_scope(scope_id, low_name, guard)
        for rc in resolved.cases:
            ig = self.arena.and_(guard, rc.guard)
            if self.arena.satisfiable(ig) is Proof.NO:
                continue
            shp = self.entity_shapes.get(rc.entity_id)
            if shp is not None and any(
                isinstance(c.value, ShapeSpec)
                and self.arena.satisfiable(self.arena.and_(ig, c.guard)) is not Proof.NO
                for c in shp.cases
            ):
                return True
            for bd in self.builder.bound_declarations(rc.entity_id):
                if any(
                    isinstance(sc.value, ShapeSpec)
                    and self.arena.satisfiable(self.arena.and_(ig, sc.guard)) is not Proof.NO
                    for sc in bd.shape.cases
                ):
                    return True
            ext_arms = self.decls_by_key.get(
                (rc.entity_id.scope, self.builder.entity_name(rc.entity_id).lower()), ()
            )
            if any(bool(a.dim_specs) for a in ext_arms):
                return True
        return False

    def _resolve_entity_intrinsic_types(
        self,
        scope_id: ScopeID,
        raw_low: str,
        active_guard: GuardID,
        origin: OriginID,
    ) -> list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]]:
        """Resolve local or cross-scope (USE/host-associated) intrinsic types for a named entity."""
        arms = self.decls_by_key.get((scope_id, raw_low), ())
        if not arms:
            resolved = self.builder.resolve_name_in_scope(scope_id, raw_low, active_guard)
            out_ext: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
            for case in resolved.cases:
                bds = self.builder.bound_declarations(case.entity_id)
                if bds:
                    for bd in bds:
                        for tc in bd.type.cases:
                            if isinstance(tc.value, IntrinsicTypeExpr):
                                g_hit = self.arena.and_(active_guard, case.guard, tc.guard)
                                if self.arena.satisfiable(g_hit) is not Proof.NO:
                                    out_ext.append((g_hit, tc.value, (origin,)))
                else:
                    im_spec = self.builder.intrinsic_module_entity(case.entity_id)
                    if im_spec is not None and isinstance(im_spec.fortran_type, IntrinsicTypeExpr):
                        g_im = self.arena.and_(active_guard, case.guard)
                        if self.arena.satisfiable(g_im) is not Proof.NO:
                            out_ext.append((g_im, im_spec.fortran_type, (origin,)))
                        continue
                    ext_scope = case.entity_id.scope
                    ext_name = self.builder.entity_name(case.entity_id).lower()
                    ext_key = (ext_scope, ext_name)
                    if ext_key not in self._active_ext_type_keys:
                        self._active_ext_type_keys.add(ext_key)
                        try:
                            ext_arms = self.decls_by_key.get(ext_key, ())
                            g_ext = self.arena.and_(active_guard, case.guard)
                            if ext_arms and self.arena.satisfiable(g_ext) is not Proof.NO:
                                out_ext.extend(
                                    self._resolve_arm_intrinsic_types(ext_arms, ext_scope, g_ext, origin)
                                )
                        finally:
                            self._active_ext_type_keys.discard(ext_key)
            if out_ext:
                return out_ext
        return self._resolve_arm_intrinsic_types(arms, scope_id, active_guard, origin)

    def _resolve_arm_intrinsic_types(
        self,
        arms: Sequence[CollectedDeclArm],
        scope_id: ScopeID,
        active_guard: GuardID,
        origin: OriginID,
    ) -> list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]]:
        """Resolve intrinsic types for collected declaration *arms* under *active_guard*."""
        out_id: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
        for arm in arms:
            if arm.is_attr_only or arm.var_type in ("PARAMETER", "DIMENSION"):
                continue
            if arm.var_type.upper().startswith(("TYPE(", "CLASS(", "RECORD")):
                continue
            cat = intrinsic_category(arm.var_type)
            kcases = self.resolve_arm_kind_cases(arm, scope_id, active_guard)
            if cat is IntrinsicCategory.CHARACTER:
                is_param_any = any(a.is_parameter for a in arms)
                if (arm.char_len_is_assumed or arm.char_len_deferred) and not is_param_any:
                    clen_obj = DeferredCharacterLength() if arm.char_len_deferred else AssumedCharacterLength()
                    for kg, kw, kp in kcases:
                        k_sel = (
                            ExplicitKind(IntegerLiteral(kw, DefaultKind()))
                            if kw is not None and kw > 0
                            else DefaultKind()
                        )
                        out_id.append(
                            (
                                kg,
                                IntrinsicTypeExpr(
                                    category=cat,
                                    kind=k_sel,
                                    character_length=clen_obj,
                                ),
                                (*kp, arm.origin, origin),
                            )
                        )
                    continue
                lcases = self.resolve_arm_char_len_cases(arm, scope_id, active_guard)
                for kg, kw, kp in kcases:
                    for lg, lw, lp in lcases:
                        ig = self.arena.and_(kg, lg)
                        if self.arena.satisfiable(ig) is not Proof.NO:
                            out_id.append((ig, make_intrinsic_type(cat, kw, lw), (*kp, *lp, origin)))
            else:
                for kg, kw, kp in kcases:
                    out_id.append((kg, make_intrinsic_type(cat, kw), (*kp, origin)))
        return out_id

    def infer_expr_type_under_guard(
        self,
        node_id: NodeID,
        scope_id: ScopeID,
        active_guard: GuardID,
        *,
        local_types: Mapping[str, IntrinsicTypeExpr] | None = None,
    ) -> list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]]:
        if self.arena.satisfiable(active_guard) is Proof.NO or not self.builder.has_source_node(node_id):
            return []
        node = self.builder.source_node(node_id)
        st = node.node_id.structural_path
        tag = str(st[1]) if len(st) > 1 else ""
        if tag == "Literal":
            lit_type = source_scalar_str(node, "lit_type").strip().upper()
            cat = intrinsic_category(lit_type)
            clen: int | None = None
            if cat is IntrinsicCategory.CHARACTER:
                lval, _ = eval_literal_value(node)
                clen = len(lval) if isinstance(lval, str) else None
            return [
                (kg, make_intrinsic_type(cat, kw, clen), kprov)
                for kg, kw, kprov in self.literal_kind_cases(node, scope_id, active_guard)
            ]
        if tag == "Identifier":
            raw = (source_scalar_str(node, "name") or source_scalar_str(node, "base_name")).strip().lower()
            if local_types is not None and raw in local_types:
                return [(active_guard, local_types[raw], (node.origin,))]
            return self._resolve_entity_intrinsic_types(scope_id, raw, active_guard, node.origin)
        if tag == "ArrayConstructor":
            ts = source_single_field(node, "type_spec")
            if isinstance(ts, SourceChild):
                ts_types = self.resolve_type_spec_under_guard(ts.node_id, scope_id, active_guard)
                if ts_types:
                    return ts_types
            for val_item in source_field(node, "values"):
                if isinstance(val_item, SourceChild):
                    t_elem = self.infer_expr_type_under_guard(
                        val_item.node_id, scope_id, active_guard, local_types=local_types
                    )
                    if t_elem:
                        return t_elem
            return []
        if tag == "ImpliedDo":
            ido_all = source_implied_do_all_parts(node)
            if ido_all is not None:
                var_name, body_ids, _s, _e, _st = ido_all
                merged_locals = dict(local_types) if local_types else {}
                ido_var_t = make_intrinsic_type(IntrinsicCategory.INTEGER, None)
                for _ig_id, _it_id, _ in self._resolve_entity_intrinsic_types(
                    scope_id, var_name.lower(), active_guard, node.origin
                ):
                    if _it_id.category is IntrinsicCategory.INTEGER:
                        ido_var_t = _it_id
                        break
                merged_locals[var_name.lower()] = ido_var_t
                return self.infer_expr_type_under_guard(
                    body_ids[0], scope_id, active_guard, local_types=merged_locals
                )
            return []
        def _infer_operand_field(
            val: object,
        ) -> list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]]:
            if isinstance(val, SourceChild):
                return self.infer_expr_type_under_guard(
                    val.node_id, scope_id, active_guard, local_types=local_types
                )
            if isinstance(val, SourceChoice):
                out_c: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
                for alt in val.alternatives:
                    for it in alt.items:
                        if isinstance(it, SourceChild):
                            alt_g = self.arena.and_(active_guard, self.builder.node_guard(it.node_id))
                            if self.arena.satisfiable(alt_g) is Proof.NO:
                                continue
                            out_c.extend(
                                self.infer_expr_type_under_guard(
                                    it.node_id, scope_id, alt_g, local_types=local_types
                                )
                            )
                        elif isinstance(it, SourceChoice):
                            out_c.extend(_infer_operand_field(it))
                return out_c
            return []

        if tag == "UnaryOp":
            solved_u = self.builder.solved_expr(node_id)
            if solved_u is not None and solved_u.guarded_type is not None:
                return [
                    (self.arena.and_(active_guard, case.guard), case.value, case.provenance)
                    for case in solved_u.guarded_type.cases
                    if isinstance(case.value, IntrinsicTypeExpr)
                    and self.arena.satisfiable(self.arena.and_(active_guard, case.guard)) is not Proof.NO
                ]
            if solved_u is not None and isinstance(solved_u.type_expr, IntrinsicTypeExpr):
                return [(active_guard, solved_u.type_expr, (node.origin,))]
            return _infer_operand_field(source_single_field(node, "operand"))
        if tag in ("MemberAccess", "MemberArrayRef"):
            solved_m = self.builder.solved_expr(node_id)
            if solved_m is not None and isinstance(solved_m.type_expr, IntrinsicTypeExpr):
                return [(active_guard, solved_m.type_expr, (node.origin,))]
            tgt_m = source_single_field(node, "target")
            mem_m = source_scalar_str(node, "member").strip().lower()
            if isinstance(tgt_m, SourceChild) and mem_m:
                dt_pair = self._resolve_expr_derived_type(tgt_m.node_id, scope_id, active_guard)
                if dt_pair is not None:
                    dt_rec_m, _dt_scope_m = dt_pair
                    resolved_mem = self._resolve_member_in_dt(dt_rec_m, mem_m, active_guard)
                    if resolved_mem is not None:
                        comp_dt_owner, comp_m = resolved_mem
                        it_m = self._member_intrinsic_type(comp_m, comp_dt_owner.scope_id, active_guard)
                        if it_m is not None:
                            return [(active_guard, it_m, (comp_m.origin or dt_rec_m.origin, node.origin))]
            return []
        if tag == "BinaryOp":
            solved_b = self.builder.solved_expr(node_id)
            if solved_b is not None and solved_b.guarded_type is not None:
                return [
                    (self.arena.and_(active_guard, case.guard), case.value, case.provenance)
                    for case in solved_b.guarded_type.cases
                    if isinstance(case.value, IntrinsicTypeExpr)
                    and self.arena.satisfiable(self.arena.and_(active_guard, case.guard)) is not Proof.NO
                ]
            if solved_b is not None and isinstance(solved_b.type_expr, IntrinsicTypeExpr):
                return [(active_guard, solved_b.type_expr, (node.origin,))]
            op = source_scalar_str(node, "op").strip().upper()
            lts = _infer_operand_field(source_single_field(node, "left"))
            rts = _infer_operand_field(source_single_field(node, "right"))
            if not lts or not rts:
                return []
            out_bt: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
            for lg, lt, lp in lts:
                for rg, rt, rp in rts:
                    ig = self.arena.and_(lg, rg)
                    if self.arena.satisfiable(ig) is Proof.NO:
                        continue
                    res_t: IntrinsicTypeExpr | None = None
                    if op == "//":
                        if lt.category is IntrinsicCategory.CHARACTER and rt.category is IntrinsicCategory.CHARACTER:
                            ll = char_len_value(lt)
                            rl = char_len_value(rt)
                            res_t = make_intrinsic_type(
                                IntrinsicCategory.CHARACTER,
                                None,
                                (ll + rl) if (ll is not None and rl is not None) else None,
                            )
                    elif op in ("+", "-", "*", "/", "**"):
                        eff_iw, eff_rw = self._scope_widths(scope_id)
                        res_t = promote_numeric(lt, rt, eff_iw, eff_rw)
                    else:
                        res_t = make_intrinsic_type(IntrinsicCategory.LOGICAL, None)
                    if res_t is not None:
                        out_bt.append((ig, res_t, (*lp, *rp, node.origin)))
            return out_bt
        if tag == "ArrayRef":
            arr_parts = source_array_subscripts(node)
            if arr_parts is not None and arr_parts[0] is not None:
                bname = arr_parts[0].lower()
                if local_types is not None and bname in local_types:
                    lt = local_types[bname]
                    if isinstance(lt, IntrinsicTypeExpr):
                        return [(active_guard, lt, (node.origin,))]
                if self._entity_is_array(scope_id, bname, active_guard):
                    return self._resolve_entity_intrinsic_types(
                        scope_id, bname, active_guard, node.origin
                    )
        sub_parts = source_substring_parts(node)
        if sub_parts is not None:
            base_name, base_target_id, lo_id, hi_id = sub_parts
            base_cases: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
            if base_name is not None:
                bname_sub = base_name.lower()
                if local_types is not None and bname_sub in local_types and isinstance(local_types[bname_sub], IntrinsicTypeExpr):
                    base_cases = [(active_guard, local_types[bname_sub], (node.origin,))]
                else:
                    base_cases = self._resolve_entity_intrinsic_types(
                        scope_id, bname_sub, active_guard, node.origin
                    )
            elif base_target_id is not None:
                base_cases = self.infer_expr_type_under_guard(
                    base_target_id, scope_id, active_guard, local_types=local_types
                )
            out_sub: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
            for bg, bt, bprov in base_cases:
                if bt.category is not IntrinsicCategory.CHARACTER:
                    continue
                kw_sub = (
                    bt.kind.expression.value
                    if isinstance(bt.kind, ExplicitKind) and isinstance(bt.kind.expression, IntegerLiteral)
                    else None
                )
                lo_cases = (
                    self.eval_const_under_guard(lo_id, scope_id, bg)
                    if lo_id is not None
                    else [(bg, 1, (node.origin,))]
                )
                parent_clen = char_len_value(bt)
                hi_cases = (
                    self.eval_const_under_guard(hi_id, scope_id, bg)
                    if hi_id is not None
                    else ([(bg, parent_clen, bprov)] if parent_clen is not None else [])
                )
                static_covered = self.arena.false()
                if lo_cases and hi_cases:
                    for lg, lv, lp in lo_cases:
                        if not isinstance(lv, int) or isinstance(lv, bool):
                            continue
                        for hg, hv, hp in hi_cases:
                            if not isinstance(hv, int) or isinstance(hv, bool):
                                continue
                            ig = self.arena.and_(lg, hg)
                            if self.arena.satisfiable(ig) is not Proof.NO:
                                static_covered = self.arena.or_(static_covered, ig)
                                out_sub.append((
                                    ig,
                                    make_intrinsic_type(IntrinsicCategory.CHARACTER, kw_sub, max(0, hv - lv + 1)),
                                    (*bprov, *lp, *hp, node.origin),
                                ))
                rem_bg = self.arena.and_(bg, self.arena.not_(static_covered))
                if self.arena.satisfiable(rem_bg) is not Proof.NO:
                    out_sub.append((
                        rem_bg,
                        make_intrinsic_type(IntrinsicCategory.CHARACTER, kw_sub, None),
                        (*bprov, node.origin),
                    ))
            return out_sub
        if tag == "FunctionCall":
            solved = self.builder.solved_expr(node_id)
            if solved is not None and solved.guarded_type is not None:
                return [(self.arena.and_(active_guard, case.guard), case.value, case.provenance)
                        for case in solved.guarded_type.cases
                        if isinstance(case.value, IntrinsicTypeExpr)
                        and self.arena.satisfiable(self.arena.and_(active_guard, case.guard)) is not Proof.NO]
            if solved is not None and isinstance(solved.type_expr, IntrinsicTypeExpr):
                return [(active_guard, solved.type_expr, (node.origin,))]
            raw_fn = (
                source_scalar_str(node, "name") or source_scalar_str(node, "base_name")
            ).strip()
            low_fn = raw_fn.lower()
            if (scope_id, low_fn) in self.decls_by_key:
                out_fa: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
                for arm in self.decls_by_key[(scope_id, low_fn)]:
                    if arm.is_attr_only or not arm.var_type or arm.var_type in ("PARAMETER", "DIMENSION"):
                        continue
                    cat = intrinsic_category(arm.var_type)
                    for kg, kw, kp in self.resolve_arm_kind_cases(arm, scope_id, active_guard):
                        if cat is IntrinsicCategory.CHARACTER:
                            for lg, lw, lp in self.resolve_arm_char_len_cases(arm, scope_id, kg):
                                out_fa.append((lg, make_intrinsic_type(cat, kw, lw), (*kp, *lp, node.origin)))
                        else:
                            out_fa.append((kg, make_intrinsic_type(cat, kw), (*kp, node.origin)))
                if out_fa:
                    return out_fa
            actuals = extract_call_actuals(node)
            user_cases = self._resolve_user_call_intrinsic_types(
                raw_fn, actuals, scope_id, active_guard, node.origin, local_types=local_types
            )
            if user_cases is not None:
                return user_cases
            return self.infer_call_type_cases(
                raw_fn.upper(), actuals, scope_id, active_guard, node.origin, local_types=local_types
            )
        return []

    def _unit_result_intrinsic_types(
        self,
        unit: CollectedUnitRecord,
        entry: CollectedEntryRecord | None,
        active_guard: GuardID,
        origin: OriginID,
    ) -> list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]]:
        if unit.unit_kind != "Function":
            return []
        res_key = (
            (entry.result_name or unit.result_name)
            if entry is not None
            else unit.result_name
        ).strip().lower()
        res_arms = (
            self.decls_by_key.get((unit.unit_scope, res_key), ())
            or self.decls_by_key.get((unit.unit_scope, unit.result_name.lower()), ())
        )
        if not res_arms:
            return []
        actual_key = (unit.unit_scope, res_arms[0].var_name.lower())
        if actual_key in self._active_ext_type_keys:
            return []
        self._active_ext_type_keys.add(actual_key)
        try:
            return self._resolve_arm_intrinsic_types(
                res_arms, unit.unit_scope, active_guard, origin
            )
        finally:
            self._active_ext_type_keys.discard(actual_key)

    def _iface_result_intrinsic_types(
        self,
        iface_proc: CollectedInterfaceProcedure,
        active_guard: GuardID,
        origin: OriginID,
    ) -> list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]]:
        if not iface_proc.return_type:
            return []
        res_t = interface_type_str_to_expr(
            iface_proc.return_type,
            char_len=iface_proc.return_length,
            builder=self.builder,
            scope_id=iface_proc.scope_id,
            guard=active_guard,
            iface_uses=iface_proc.uses,
        )
        if isinstance(res_t, IntrinsicTypeExpr):
            return [(active_guard, res_t, (origin,))]
        return []

    def _expr_rank_for_overload(
        self,
        node_id: NodeID,
        scope_id: ScopeID,
        active_guard: GuardID,
    ) -> int:
        solved = self.builder.solved_expr(node_id)
        if solved is not None:
            return solved.rank
        if not self.builder.has_source_node(node_id):
            return 0
        node = self.builder.source_node(node_id)
        st = node.node_id.structural_path
        tag = str(st[1]) if len(st) > 1 else ""
        if tag == "Identifier":
            low = (
                source_scalar_str(node, "name") or source_scalar_str(node, "base_name")
            ).strip().lower()
            if not low:
                return 0
            arms = self.decls_by_key.get((scope_id, low), ())
            eff_guard = active_guard
            if not arms:
                res = self.builder.resolve_name_in_scope(scope_id, low, active_guard)
                for rc in res.cases:
                    ig = self.arena.and_(active_guard, rc.guard)
                    if self.arena.satisfiable(ig) is not Proof.NO:
                        orig = rc.edge.original_name.lower() if rc.edge is not None else low
                        arms = tuple(
                            a
                            for a in self.builder.decl_arms_for_key(rc.entity_id.scope, orig)
                            if a.entity_id == rc.entity_id
                        )
                        if arms:
                            eff_guard = ig
                            break
            active_arms = [
                a
                for a in arms
                if self.arena.satisfiable(self.arena.and_(eff_guard, a.guard)) is not Proof.NO
            ]
            if active_arms:
                saw_shape = False
                for a in active_arms:
                    sgv = self.entity_shapes.get(a.entity_id)
                    if sgv is None:
                        continue
                    saw_shape = True
                    for sc in sgv.cases:
                        if (
                            isinstance(sc.value, ShapeSpec)
                            and self.arena.satisfiable(self.arena.and_(eff_guard, sc.guard)) is not Proof.NO
                        ):
                            return len(sc.value.dimensions)
                if saw_shape:
                    return 0
                return max((len(a.dim_specs) for a in active_arms if a.dim_specs), default=0)
        if tag in ("ArrayRef", "MemberArrayRef"):
            ap = source_array_subscripts(node)
            if ap is not None:
                return sum(1 for spec in ap[1] if spec.is_range)
        return 0

    def _resolve_user_call_intrinsic_types(
        self,
        raw_fn: str,
        actuals: list[tuple[str | None, NodeID]],
        scope_id: ScopeID,
        active_guard: GuardID,
        origin: OriginID,
        *,
        local_types: Mapping[str, IntrinsicTypeExpr] | None = None,
    ) -> list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] | None:
        """Resolve return type of a generic, module/host/use, interface, or external function call.

        Returns ``None`` when *raw_fn* should still be treated as an intrinsic call
        by ``infer_call_type_cases``.  Returns a list (possibly empty for a
        non-intrinsic return type such as a derived type or constructor) when the
        call resolved to a user entity or cannot be an intrinsic.
        """
        low_fn = raw_fn.lower()
        is_known_intrinsic = raw_fn.upper() in FORTRAN_INTRINSIC_TO_C
        if self.builder.visible_generics_in_scope(scope_id, low_fn):
            actual_facts: list[tuple[str | None, TypeExpr | None, int]] = []
            for kw, aid in actuals:
                dt_pair = self._resolve_expr_derived_type(aid, scope_id, active_guard)
                if dt_pair is not None:
                    act_t: TypeExpr | None = DerivedTypeExpr(
                        type_id=dt_pair[0].type_id,
                        polymorphic=False,
                        parameters=(),
                    )
                else:
                    acases = self.infer_expr_type_under_guard(
                        aid, scope_id, active_guard, local_types=local_types
                    )
                    act_t = acases[0][1] if acases else None
                act_r = self._expr_rank_for_overload(aid, scope_id, active_guard)
                actual_facts.append((kw, act_t, act_r))
            gen_match = self.builder.resolve_generic_specific(
                scope_id,
                low_fn,
                actual_facts,
                False,
                active_guard,
                entity_shapes=self.entity_shapes,
            )
            if gen_match is not None:
                _sp_name, target_u, iface_p, target_e = gen_match
                out_g: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
                cov_g = self.arena.false()
                if target_u is not None:
                    tg = self.arena.and_(
                        active_guard, self.builder.node_guard(target_u.unit_node_id)
                    )
                    if target_e is not None:
                        tg = self.arena.and_(tg, target_e.guard)
                    if self.arena.satisfiable(tg) is not Proof.NO:
                        out_g.extend(self._unit_result_intrinsic_types(target_u, target_e, tg, origin))
                        cov_g = self.arena.or_(cov_g, tg)
                rem_g = self.arena.and_(active_guard, self.arena.not_(cov_g))
                if iface_p is not None and self.arena.satisfiable(rem_g) is not Proof.NO:
                    ig = self.arena.and_(rem_g, iface_p.guard)
                    if self.arena.satisfiable(ig) is not Proof.NO:
                        out_g.extend(self._iface_result_intrinsic_types(iface_p, ig, origin))
                return out_g
            return None if is_known_intrinsic else []

        res_name = self.builder.resolve_name_in_scope(scope_id, low_fn, active_guard)
        for rc in res_name.cases:
            if self.arena.satisfiable(self.arena.and_(active_guard, rc.guard)) is Proof.NO:
                continue
            im_spec = self.builder.intrinsic_module_entity(rc.entity_id)
            if im_spec is not None and im_spec.kind_category == "intrinsic_proc":
                return None

        out: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
        covered = self.arena.false()
        matched_user = False

        target_u = self.builder.resolve_contained_or_external_procedure(scope_id, low_fn)
        if target_u is not None and is_known_intrinsic:
            if not target_u.is_module_procedure and target_u.parent_scope is None:
                target_u = None
        if target_u is not None and target_u.unit_kind == "Function":
            tg = self.arena.and_(active_guard, self.builder.node_guard(target_u.unit_node_id))
            if self.arena.satisfiable(tg) is not Proof.NO:
                matched_user = True
                out.extend(self._unit_result_intrinsic_types(target_u, None, tg, origin))
                covered = self.arena.or_(covered, tg)

        rem = self.arena.and_(active_guard, self.arena.not_(covered))
        if self.arena.satisfiable(rem) is not Proof.NO:
            for ig_h, ip_h in self.builder.find_interface_procs_with_guards(scope_id, low_fn, rem):
                if ip_h.return_type:
                    matched_user = True
                    out.extend(self._iface_result_intrinsic_types(ip_h, ig_h, origin))
                    covered = self.arena.or_(covered, ig_h)

        if not matched_user and not is_known_intrinsic:
            ext_entry = self.builder.resolve_external_entry(scope_id, low_fn)
            if ext_entry is not None:
                eu, ee = ext_entry
                if eu.unit_kind == "Function":
                    eg = self.arena.and_(
                        active_guard, self.builder.node_guard(eu.unit_node_id), ee.guard
                    )
                    if self.arena.satisfiable(eg) is not Proof.NO:
                        matched_user = True
                        out.extend(self._unit_result_intrinsic_types(eu, ee, eg, origin))

        if matched_user:
            return out
        if not is_known_intrinsic and self.builder.resolve_derived_type_in_scope(
            scope_id, low_fn, active_guard
        ) is not None:
            return []
        return None

    def infer_call_type_cases(
        self,
        fn_name: str,
        actuals: list[tuple[str | None, NodeID]],
        scope_id: ScopeID,
        active_guard: GuardID,
        origin: OriginID,
        *,
        local_types: Mapping[str, IntrinsicTypeExpr] | None = None,
    ) -> list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]]:
        eff_iw, eff_rw = self._scope_widths(scope_id)
        if fn_name in (
            "PRESENT",
            "ISNAN",
            "C_ASSOCIATED",
            "IEEE_IS_NAN",
            "IEEE_IS_FINITE",
            "IEEE_SUPPORT_INF",
            "IEEE_SUPPORT_NAN",
            "IEEE_IS_NORMAL",
            "IEEE_SUPPORT_DATATYPE",
            "BGE",
            "BGT",
            "BLE",
            "BLT",
            "LGE",
            "LGT",
            "LLE",
            "LLT",
            "IS_CONTIGUOUS",
            "IS_IOSTAT_END",
            "IS_IOSTAT_EOR",
            "ISATTY",
            "PARITY",
        ):
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.LOGICAL, None), (origin,))]
        if fn_name in ("ETIME", "SECOND", "RAND", "AMOD", "AMAX0", "AMIN0", "ALGAMA"):
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.REAL, 4), (origin,))]
        if fn_name in (
            "DSECND",
            "DFLOAT",
            "DREAL",
            "DDIM",
            "DSIGN",
            "DINT",
            "DNINT",
            "DACOS",
            "DASIN",
            "DATAN",
            "DATAN2",
            "DCOSH",
            "DSINH",
            "DTANH",
            "DACOSH",
            "DASINH",
            "DATANH",
            "DGAMMA",
            "DLGAMA",
            "DMOD",
            "ZABS",
            "DIMAG",
        ):
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.REAL, 8), (origin,))]
        if fn_name in ("CDCOS", "CDEXP", "CDLOG", "CDSIN", "CDSQRT", "ZCOS", "ZEXP", "ZLOG", "ZSIN", "ZSQRT"):
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.COMPLEX, 8), (origin,))]
        if fn_name == "INT1":
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.INTEGER, 1), (origin,))]
        if fn_name == "FSTAT":
            # Measured across reference compilers (#29):
            #   - Intel IFPORT::fstat always returns INTEGER(4) (-i4 and -i8).
            #   - GNU bare FSTAT returns default INTEGER (kind 4 under -i4, kind 8 under -i8).
            mod_res_fs = self.builder.resolve_name_in_scope(scope_id, "fstat", active_guard)
            out_fs: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
            covered_fs = self.arena.false()
            for mc in mod_res_fs.cases:
                im_spec = self.builder.intrinsic_module_entity(mc.entity_id)
                if (
                    im_spec is not None
                    and im_spec.kind_category == "intrinsic_proc"
                    and isinstance(im_spec.fortran_type, IntrinsicTypeExpr)
                ):
                    cg = self.arena.and_(active_guard, mc.guard)
                    if self.arena.satisfiable(cg) is not Proof.NO:
                        out_fs.append((cg, im_spec.fortran_type, (origin,)))
                        covered_fs = self.arena.or_(covered_fs, cg)
            rem_fs = self.arena.and_(active_guard, self.arena.not_(covered_fs))
            if self.arena.satisfiable(rem_fs) is not Proof.NO:
                out_fs.append((rem_fs, make_intrinsic_type(IntrinsicCategory.INTEGER, None), (origin,)))
            return out_fs
        if fn_name in ("INT2", "FGETC", "FPUTC", "FTELL", "UNLINK", "FSEEK", "SLEEP", "SYSTEM"):
            if fn_name == "INT2":
                return [(active_guard, make_intrinsic_type(IntrinsicCategory.INTEGER, 2), (origin,))]
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.INTEGER, None), (origin,))]
        if fn_name in ("INT4", "GETCWD"):
            # Both GNU bare GETCWD (including -fdefault-integer-8) and Intel IFPORT::getcwd
            # return INTEGER(4), matching f2c::fortran_getcwd's f2c_i4 return type.
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.INTEGER, 4), (origin,))]
        if fn_name in ("C_SIZEOF", "SIZEOF", "LOC", "INT8", "MCLOCK8"):
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.INTEGER, 8), (origin,))]
        if fn_name in (
            "STORAGE_SIZE",
            "COMMAND_ARGUMENT_COUNT",
            "IARGC",
            "MCLOCK",
            "IDIM",
            "ISIGN",
            "IDNINT",
            "LNBLNK",
            "EXPONENT",
            "MAX1",
            "MIN1",
            "IRAND",
            "TIME",
        ):
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.INTEGER, None), (origin,))]
        if fn_name in ("MASKL", "MASKR", "POPCNT", "POPPAR", "LEADZ", "TRAILZ"):
            bound_mk, _ = bind_intrinsic_args(actuals, ("i", "kind"))
            if "kind" in bound_mk:
                kvals = self.eval_const_under_guard(bound_mk["kind"], scope_id, active_guard)
                return [
                    (kg, make_intrinsic_type(IntrinsicCategory.INTEGER, kv), (*kp, origin))
                    for kg, kv, kp in kvals
                    if isinstance(kv, int) and not isinstance(kv, bool)
                ]
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.INTEGER, None), (origin,))]
        if fn_name == "LOGICAL":
            # F2018 16.9.121: LOGICAL(L [, KIND]) is logical of the KIND
            # selector's kind, else of DEFAULT logical kind — never L's kind.
            bound_lg, _ = bind_intrinsic_args(actuals, ("l", "kind"))
            if "kind" in bound_lg:
                kvals_lg = self.eval_const_under_guard(bound_lg["kind"], scope_id, active_guard)
                return [
                    (kg, make_intrinsic_type(IntrinsicCategory.LOGICAL, kv), (*kp, origin))
                    for kg, kv, kp in kvals_lg
                    if isinstance(kv, int) and not isinstance(kv, bool)
                ]
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.LOGICAL, None), (origin,))]
        if fn_name in (
            "HYPOT",
            "ERFC_SCALED",
            "BESSEL_J0",
            "BESSEL_J1",
            "BESSEL_Y0",
            "BESSEL_Y1",
            "BESJ0",
            "BESJ1",
            "BESY0",
            "BESY1",
        ):
            if actuals:
                return self.infer_expr_type_under_guard(
                    actuals[0][1], scope_id, active_guard, local_types=local_types
                )
            return []
        if fn_name in ("BESSEL_JN", "BESSEL_YN", "BESJN", "BESYN"):
            x_idx = 2 if len(actuals) >= 3 and fn_name in ("BESSEL_JN", "BESSEL_YN") else (1 if len(actuals) >= 2 else 0)
            if actuals:
                return self.infer_expr_type_under_guard(
                    actuals[x_idx][1], scope_id, active_guard, local_types=local_types
                )
            return []
        if fn_name == "NORM2":
            if actuals:
                acases = self.infer_expr_type_under_guard(
                    actuals[0][1], scope_id, active_guard, local_types=local_types
                )
                return [
                    (
                        ag,
                        make_intrinsic_type(
                            IntrinsicCategory.REAL,
                            None
                            if isinstance(at.kind, DefaultKind)
                            else effective_width(at, eff_iw, eff_rw),
                        )
                        if at.category is IntrinsicCategory.COMPLEX
                        else at,
                        (*ap, origin),
                    )
                    for ag, at, ap in acases
                ]
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.REAL, None), (origin,))]
        if fn_name in ("AND", "OR", "XOR", "IAND", "IOR", "IEOR"):
            if len(actuals) >= 2:
                t0s = self.infer_expr_type_under_guard(actuals[0][1], scope_id, active_guard, local_types=local_types)
                t1s = self.infer_expr_type_under_guard(actuals[1][1], scope_id, active_guard, local_types=local_types)
                out_bit: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
                for g0, ty0, p0 in t0s:
                    for g1, ty1, p1 in t1s:
                        ig = self.arena.and_(g0, g1)
                        if self.arena.satisfiable(ig) is Proof.NO:
                            continue
                        if fn_name in ("AND", "OR", "XOR") and ty0.category is IntrinsicCategory.LOGICAL and ty1.category is IntrinsicCategory.LOGICAL:
                            w_l = (
                                None
                                if isinstance(ty0.kind, DefaultKind) and isinstance(ty1.kind, DefaultKind)
                                else max(effective_width(ty0, eff_iw, eff_rw), effective_width(ty1, eff_iw, eff_rw))
                            )
                            out_bit.append((ig, make_intrinsic_type(IntrinsicCategory.LOGICAL, w_l), (*p0, *p1, origin)))
                            continue
                        pt = promote_numeric(ty0, ty1, eff_iw, eff_rw)
                        out_bit.append((
                            ig,
                            pt if pt is not None else make_intrinsic_type(IntrinsicCategory.INTEGER, None),
                            (*p0, *p1, origin),
                        ))
                if out_bit:
                    return out_bit
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.INTEGER, None), (origin,))]
        if fn_name == "TRANSFER":
            if len(actuals) >= 2:
                return self.infer_expr_type_under_guard(
                    actuals[1][1], scope_id, active_guard, local_types=local_types
                )
            return []
        if fn_name in ("SIZE", "SHAPE", "LBOUND", "UBOUND", "COUNT", "MAXLOC", "MINLOC", "FINDLOC", "RANK"):
            if fn_name in ("SIZE", "LBOUND", "UBOUND", "COUNT", "SHAPE", "MAXLOC", "MINLOC", "FINDLOC"):
                pnames = (
                    ("array", "dim", "kind")
                    if fn_name in ("SIZE", "LBOUND", "UBOUND")
                    else ("mask", "dim", "kind")
                    if fn_name == "COUNT"
                    else ("array", "value", "dim", "mask", "kind", "back")
                    if fn_name == "FINDLOC"
                    else ("array", "dim", "mask", "kind", "back")
                    if fn_name in ("MAXLOC", "MINLOC")
                    else ("source", "kind")
                )
                bound_i, _ = bind_intrinsic_args(actuals, pnames)
                if "kind" in bound_i:
                    kvals = self.eval_const_under_guard(bound_i["kind"], scope_id, active_guard)
                    return [
                        (kg, make_intrinsic_type(IntrinsicCategory.INTEGER, kv), (*kp, origin))
                        for kg, kv, kp in kvals
                        if isinstance(kv, int) and not isinstance(kv, bool)
                    ]
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.INTEGER, None), (origin,))]
        if fn_name in ("ANY", "ALL"):
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.LOGICAL, None), (origin,))]
        if fn_name in ("DOT_PRODUCT", "MATMUL"):
            if len(actuals) >= 2:
                t0s = self.infer_expr_type_under_guard(
                    actuals[0][1], scope_id, active_guard, local_types=local_types
                )
                t1s = self.infer_expr_type_under_guard(
                    actuals[1][1], scope_id, active_guard, local_types=local_types
                )
                out_dm: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
                for g0, ty0, p0 in t0s:
                    for g1, ty1, p1 in t1s:
                        ig = self.arena.and_(g0, g1)
                        if self.arena.satisfiable(ig) is Proof.NO:
                            continue
                        if ty0.category is IntrinsicCategory.LOGICAL and ty1.category is IntrinsicCategory.LOGICAL:
                            out_dm.append((ig, make_intrinsic_type(IntrinsicCategory.LOGICAL, None), (*p0, *p1, origin)))
                        else:
                            pt = promote_numeric(ty0, ty1, eff_iw, eff_rw)
                            if pt is not None:
                                out_dm.append((ig, pt, (*p0, *p1, origin)))
                return out_dm
            return []
        if fn_name in (
            "SUM",
            "PRODUCT",
            "MINVAL",
            "MAXVAL",
            "IALL",
            "IANY",
            "IPARITY",
            "RESHAPE",
            "TRANSPOSE",
            "PACK",
            "UNPACK",
            "CSHIFT",
            "EOSHIFT",
            "SPREAD",
        ):
            dnames = ARRAY_TRANSFORM_DUMMY_NAMES.get(fn_name, ("array",))
            bound_at, _ = bind_intrinsic_args(actuals, tuple(d.lower() for d in dnames))
            key_arg = (
                "vector"
                if fn_name == "UNPACK"
                else "matrix"
                if fn_name == "TRANSPOSE"
                else "source"
                if fn_name in ("RESHAPE", "SPREAD")
                else "array"
            )
            src_node = bound_at.get(key_arg) or (actuals[0][1] if actuals else None)
            if src_node is not None:
                return self.infer_expr_type_under_guard(
                    src_node, scope_id, active_guard, local_types=local_types
                )
            return []
        if fn_name in ("AINT", "ANINT"):
            bound_an, _ = bind_intrinsic_args(actuals, ("a", "kind"))
            if "kind" in bound_an:
                kvals = self.eval_const_under_guard(bound_an["kind"], scope_id, active_guard)
                if kvals:
                    return [
                        (kg, make_intrinsic_type(IntrinsicCategory.REAL, kv), (*kp, origin))
                        for kg, kv, kp in kvals
                        if isinstance(kv, int) and not isinstance(kv, bool)
                    ]
            if actuals:
                return self.infer_expr_type_under_guard(
                    actuals[0][1], scope_id, active_guard, local_types=local_types
                )
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.REAL, None), (origin,))]
        if fn_name in (
            "SQRT", "DSQRT", "CSQRT", "EXP", "DEXP", "CEXP", "LOG", "ALOG", "DLOG", "CLOG",
            "LOG10", "ALOG10", "DLOG10", "SIN", "DSIN", "CSIN", "COS", "DCOS", "CCOS",
            "TAN", "DTAN", "COTAN", "DCOTAN", "CCOTAN", "ZCOTAN",
            "ASIN", "ACOS", "ATAN", "ATAN2", "SINH", "COSH", "TANH",
            "ASINH", "ACOSH", "ATANH", "SIND", "COSD", "TAND", "ATAND", "ATAN2D",
            "ERF", "ERFC", "GAMMA", "LGAMMA", "LOG_GAMMA",
            "FRACTION", "NEAREST", "RRSPACING", "SCALE", "SET_EXPONENT", "SPACING",
        ):
            if actuals:
                acases = self.infer_expr_type_under_guard(
                    actuals[0][1], scope_id, active_guard, local_types=local_types
                )
                return [
                    (
                        ag,
                        at if at.category in (IntrinsicCategory.REAL, IntrinsicCategory.COMPLEX)
                        else make_intrinsic_type(IntrinsicCategory.REAL, None),
                        (*ap, origin),
                    )
                    for ag, at, ap in acases
                ]
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.REAL, None), (origin,))]
        if fn_name in (
            "KIND",
            "SELECTED_INT_KIND",
            "SELECTED_REAL_KIND",
            "SELECTED_CHAR_KIND",
            "BIT_SIZE",
            "DIGITS",
            "PRECISION",
            "RANGE",
            "RADIX",
            "MINEXPONENT",
            "MAXEXPONENT",
            "IFIX",
            "IDINT",
        ):
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.INTEGER, None), (origin,))]
        if fn_name in ("INDEX", "SCAN", "VERIFY"):
            sec_key = "substring" if fn_name == "INDEX" else "set"
            bound, _ = bind_intrinsic_args(actuals, ("string", sec_key, "back", "kind"))
            if "kind" in bound:
                kvals = self.eval_const_under_guard(bound["kind"], scope_id, active_guard)
                return [
                    (kg, make_intrinsic_type(IntrinsicCategory.INTEGER, kv), (*kp, origin))
                    for kg, kv, kp in kvals
                    if isinstance(kv, int) and not isinstance(kv, bool)
                ]
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.INTEGER, None), (origin,))]
        if fn_name in ("LEN", "LEN_TRIM", "ICHAR", "IACHAR", "INT", "FLOOR", "CEILING", "NINT"):
            bound, _ = bind_intrinsic_args(actuals, ("x", "kind"))
            if "kind" in bound:
                kvals = self.eval_const_under_guard(bound["kind"], scope_id, active_guard)
                return [
                    (kg, make_intrinsic_type(IntrinsicCategory.INTEGER, kv), (*kp, origin))
                    for kg, kv, kp in kvals
                    if isinstance(kv, int) and not isinstance(kv, bool)
                ]
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.INTEGER, None), (origin,))]
        if fn_name in ("CHAR", "ACHAR", "NEW_LINE"):
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.CHARACTER, None, 1), (origin,))]
        if fn_name == "TRIM":
            bound_tm, _ = bind_intrinsic_args(actuals, ("string",))
            if "string" in bound_tm:
                sc = self.eval_const_under_guard(bound_tm["string"], scope_id, active_guard)
                out_tm: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
                for sg, sv, sp in sc:
                    if isinstance(sv, str):
                        out_tm.append((
                            sg,
                            make_intrinsic_type(IntrinsicCategory.CHARACTER, None, len(sv.rstrip(" "))),
                            (*sp, origin),
                        ))
                if out_tm:
                    return out_tm
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.CHARACTER, None, None), (origin,))]
        if fn_name in ("ADJUSTL", "ADJUSTR", "REPEAT"):
            bound, _ = bind_intrinsic_args(actuals, ("string", "ncopies"))
            if fn_name == "REPEAT" and "string" in bound and "ncopies" in bound:
                sc = self.eval_const_under_guard(bound["string"], scope_id, active_guard)
                nc = self.eval_const_under_guard(bound["ncopies"], scope_id, active_guard)
                if sc and nc:
                    out_rep: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
                    for sg, sv, sp in sc:
                        for ng, nv, np in nc:
                            ig = self.arena.and_(sg, ng)
                            if (
                                self.arena.satisfiable(ig) is not Proof.NO
                                and isinstance(sv, str)
                                and isinstance(nv, int)
                                and not isinstance(nv, bool)
                            ):
                                out_rep.append((
                                    ig,
                                    make_intrinsic_type(IntrinsicCategory.CHARACTER, None, len(sv) * max(0, nv)),
                                    (*sp, *np, origin),
                                ))
                    if out_rep:
                        return out_rep
                return [(active_guard, make_intrinsic_type(IntrinsicCategory.CHARACTER, None), (origin,))]
            if "string" in bound:
                t_adj = self.infer_expr_type_under_guard(
                    bound["string"], scope_id, active_guard, local_types=local_types
                )
                if t_adj:
                    return t_adj
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.CHARACTER, None), (origin,))]
        if fn_name in ("DBLE", "DPROD"):
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.REAL, KIND_DOUBLE), (origin,))]
        if fn_name == "SNGL":
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.REAL, 4), (origin,))]
        if fn_name in ("REAL", "FLOAT"):
            bound, _ = bind_intrinsic_args(actuals, ("a", "kind"))
            if "kind" in bound:
                kvals = self.eval_const_under_guard(bound["kind"], scope_id, active_guard)
                return [
                    (kg, make_intrinsic_type(IntrinsicCategory.REAL, kv), (*kp, origin))
                    for kg, kv, kp in kvals
                    if isinstance(kv, int) and not isinstance(kv, bool)
                ]
            if "a" in bound and fn_name == "REAL":
                acases = self.infer_expr_type_under_guard(bound["a"], scope_id, active_guard)
                out_rl: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
                for ag, at, ap in acases:
                    if at.category is IntrinsicCategory.COMPLEX:
                        kw = effective_width(at, eff_iw, eff_rw)
                        is_def = isinstance(at.kind, DefaultKind)
                        out_rl.append((
                            ag,
                            make_intrinsic_type(IntrinsicCategory.REAL, None if is_def else kw),
                            (*ap, origin),
                        ))
                    else:
                        out_rl.append((ag, make_intrinsic_type(IntrinsicCategory.REAL, None), (*ap, origin)))
                if out_rl:
                    return out_rl
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.REAL, None), (origin,))]
        if fn_name in ("CMPLX", "DCMPLX", "COMPLEX"):
            if fn_name == "DCMPLX":
                return [(active_guard, make_intrinsic_type(IntrinsicCategory.COMPLEX, KIND_DOUBLE), (origin,))]
            if fn_name == "COMPLEX" and actuals:
                t0s = self.infer_expr_type_under_guard(actuals[0][1], scope_id, active_guard, local_types=local_types)
                t1s = (
                    self.infer_expr_type_under_guard(actuals[1][1], scope_id, active_guard, local_types=local_types)
                    if len(actuals) >= 2
                    else t0s
                )
                out_cx_t: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
                for g0, ty0, p0 in t0s:
                    for g1, ty1, p1 in t1s:
                        ig = self.arena.and_(g0, g1)
                        if self.arena.satisfiable(ig) is Proof.NO:
                            continue
                        pt = promote_numeric(ty0, ty1, eff_iw, eff_rw)
                        kw_c = (
                            None
                            if pt is None or isinstance(pt.kind, DefaultKind)
                            else effective_width(pt, eff_iw, eff_rw)
                        )
                        out_cx_t.append((ig, make_intrinsic_type(IntrinsicCategory.COMPLEX, kw_c), (*p0, *p1, origin)))
                if out_cx_t:
                    return out_cx_t
                return [(active_guard, make_intrinsic_type(IntrinsicCategory.COMPLEX, None), (origin,))]
            bound, _ = bind_intrinsic_args(actuals, ("x", "y", "kind"))
            if "kind" in bound:
                kvals = self.eval_const_under_guard(bound["kind"], scope_id, active_guard)
                return [
                    (kg, make_intrinsic_type(IntrinsicCategory.COMPLEX, kv), (*kp, origin))
                    for kg, kv, kp in kvals
                    if isinstance(kv, int) and not isinstance(kv, bool)
                ]
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.COMPLEX, None), (origin,))]
        if fn_name in ("AIMAG", "DIMAG", "IMAG"):
            if actuals:
                acases = self.infer_expr_type_under_guard(
                    actuals[0][1], scope_id, active_guard, local_types=local_types
                )
                return [
                    (
                        ag,
                        make_intrinsic_type(
                            IntrinsicCategory.REAL,
                            KIND_DOUBLE
                            if fn_name == "DIMAG"
                            else (
                                None
                                if isinstance(at.kind, DefaultKind)
                                else effective_width(at, eff_iw, eff_rw)
                            ),
                        ),
                        (*ap, origin),
                    )
                    for ag, at, ap in acases
                ]
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.REAL, None), (origin,))]
        if fn_name in ("CONJG", "DCONJG"):
            if fn_name == "DCONJG":
                return [(active_guard, make_intrinsic_type(IntrinsicCategory.COMPLEX, KIND_DOUBLE), (origin,))]
            if actuals:
                return self.infer_expr_type_under_guard(
                    actuals[0][1], scope_id, active_guard, local_types=local_types
                )
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.COMPLEX, None), (origin,))]
        if fn_name in ("ABS", "IABS", "DABS", "CABS", "CDABS"):
            if fn_name == "IABS":
                return [(active_guard, make_intrinsic_type(IntrinsicCategory.INTEGER, None), (origin,))]
            if fn_name in ("DABS", "CDABS"):
                return [(active_guard, make_intrinsic_type(IntrinsicCategory.REAL, KIND_DOUBLE), (origin,))]
            if fn_name == "CABS":
                return [(active_guard, make_intrinsic_type(IntrinsicCategory.REAL, 4), (origin,))]
            if actuals:
                acases = self.infer_expr_type_under_guard(
                    actuals[0][1], scope_id, active_guard, local_types=local_types
                )
                return [
                    (
                        ag,
                        (
                            make_intrinsic_type(
                                IntrinsicCategory.REAL,
                                None
                                if isinstance(at.kind, DefaultKind)
                                else effective_width(at, eff_iw, eff_rw),
                            )
                            if at.category is IntrinsicCategory.COMPLEX
                            else at
                        ),
                        (*ap, origin),
                    )
                    for ag, at, ap in acases
                ]
            return []
        if fn_name == "BTEST":
            return [(active_guard, make_intrinsic_type(IntrinsicCategory.LOGICAL, None), (origin,))]
        if fn_name in ("MIN", "MAX", "MOD", "MODULO", "SIGN", "DIM", "MERGE"):
            arg_nodes = [a[1] for a in (actuals[:2] if fn_name == "MERGE" else actuals)]
            if not arg_nodes:
                return []
            cur = self.infer_expr_type_under_guard(
                arg_nodes[0], scope_id, active_guard, local_types=local_types
            )
            for nxt in arg_nodes[1:]:
                next_types = self.infer_expr_type_under_guard(
                    nxt, scope_id, active_guard, local_types=local_types
                )
                merged: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
                for cur_g, cur_t, cur_p in cur:
                    for nxt_g, nxt_t, nxt_p in next_types:
                        ig = self.arena.and_(cur_g, nxt_g)
                        if self.arena.satisfiable(ig) is Proof.NO:
                            continue
                        if cur_t.category is IntrinsicCategory.CHARACTER and nxt_t.category is IntrinsicCategory.CHARACTER:
                            ll = char_len_value(cur_t)
                            rl = char_len_value(nxt_t)
                            merged.append((
                                ig,
                                make_intrinsic_type(
                                    IntrinsicCategory.CHARACTER,
                                    None,
                                    max(ll, rl) if (ll is not None and rl is not None) else None,
                                ),
                                (*cur_p, *nxt_p, origin),
                            ))
                        elif (
                            cur_t.category is IntrinsicCategory.LOGICAL
                            and nxt_t.category is IntrinsicCategory.LOGICAL
                            and fn_name == "MERGE"
                        ):
                            merged.append((ig, cur_t, (*cur_p, *nxt_p, origin)))
                        else:
                            pt = promote_numeric(cur_t, nxt_t, eff_iw, eff_rw)
                            if pt is not None:
                                merged.append((ig, pt, (*cur_p, *nxt_p, origin)))
                cur = merged
            return cur
        if actuals:
            return self.infer_expr_type_under_guard(
                actuals[0][1], scope_id, active_guard, local_types=local_types
            )
        mod_res_ct = self.builder.resolve_name_in_scope(scope_id, fn_name.lower(), active_guard)
        out_im: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
        for mc in mod_res_ct.cases:
            im_spec = self.builder.intrinsic_module_entity(mc.entity_id)
            if (
                im_spec is not None
                and im_spec.kind_category == "intrinsic_proc"
                and isinstance(im_spec.fortran_type, IntrinsicTypeExpr)
            ):
                cg = self.arena.and_(active_guard, mc.guard)
                if self.arena.satisfiable(cg) is not Proof.NO:
                    out_im.append((cg, im_spec.fortran_type, (origin,)))
        if out_im:
            return out_im
        return []

