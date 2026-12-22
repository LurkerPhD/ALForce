"""Constant, inquiry, intrinsic, and guarded type evaluation helpers for SemanticSolvePass."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
import math
from typing import cast

from alforce.hir.guards import GuardArena, Proof
from alforce.hir.semantic_builder import (
    CollectedDeclArm,
    SemanticBuilder,
    source_array_subscripts,
    source_field,
    source_implied_do_all_parts,
    source_scalar_str,
    source_single_field,
    source_substring_parts,
)
from alforce.hir.semantic_plans import NoShape, ShapeSpec
from alforce.hir.semantic_values import (
    BuildConstantExpression,
    ConstArrayValue,
    EntityID,
    GuardedValue,
    GuardID,
    IntrinsicTypeExpr,
    NodeID,
    OriginID,
    ParameterValue,
    ScalarConstValue,
    ScopeID,
)
from alforce.lexer.lexer import is_defined_operator
from alforce.intrinsics import CONSTANT_ELEMENTAL_INTRINSICS
from alforce.hir.source_model import (
    SourceChild,
    SourceChoice,
    SourceLiteralKindForm,
    SourceLiteralKindSyntax,
    SourceNode,
)
from alforce.passes.solve_array_const import (
    MAX_CONST_ARRAY_ELEMENTS,
    apply_binary_semantic_const,
    apply_unary_semantic_const,
    coerce_scalar_to_type,
    eval_const_array_subscript,
)


from alforce.passes._const_derived import _ConstDerivedMixin
from alforce.passes._const_helpers import (
    ALLOWED_KINDS,
    CONST_VALUE,
    SCALAR_VALUE,
    _ConstStruct,
    _ConstStructArray,
    apply_binary_const,
    apply_unary_const,
    bind_intrinsic_args,
    char_len_value,
    collect_node_ref_names,
    effective_width,
    eval_literal_value,
    extract_call_actuals,
    intrinsic_category,
    is_numeric,
    make_intrinsic_type,
    promote_numeric,
    unique_const_if_covered,
)
from alforce.passes._const_intrinsics import _ConstIntrinsicsMixin
from alforce.passes._const_types import _ConstTypesMixin

__all__ = [
    "ALLOWED_KINDS",
    "CONST_VALUE",
    "GuardConstEvaluator",
    "SCALAR_VALUE",
    "_ConstStruct",
    "_ConstStructArray",
    "apply_binary_const",
    "apply_unary_const",
    "bind_intrinsic_args",
    "char_len_value",
    "collect_node_ref_names",
    "effective_width",
    "eval_literal_value",
    "extract_call_actuals",
    "intrinsic_category",
    "is_numeric",
    "make_intrinsic_type",
    "promote_numeric",
    "unique_const_if_covered",
]


@dataclass(frozen=True, slots=True)
class GuardConstEvaluator(
    _ConstTypesMixin,
    _ConstIntrinsicsMixin,
    _ConstDerivedMixin,
):
    """Read-only guard-aware constant, inquiry, and intrinsic type evaluator."""

    builder: SemanticBuilder
    arena: GuardArena
    decls_by_key: Mapping[tuple[ScopeID, str], Sequence[CollectedDeclArm]]
    param_entities_by_key: Mapping[tuple[ScopeID, str], EntityID]
    int_w: int
    real_w: int
    entity_shapes: dict[EntityID, GuardedValue[ShapeSpec | NoShape]] = field(
        default_factory=dict
    )
    _active_ext_type_keys: set[tuple[ScopeID, str]] = field(
        default_factory=set, init=False, repr=False
    )
    _derived_const_cache: dict[
        tuple[EntityID, GuardID, ScopeID],
        list[tuple[GuardID, _ConstStruct | _ConstStructArray, tuple[OriginID, ...]]],
    ] = field(default_factory=dict, init=False, repr=False)


    def _expand_ctor_item(
        self,
        item_id: NodeID,
        scope_id: ScopeID,
        active_guard: GuardID,
        local_env: Mapping[str, ScalarConstValue] | None,
        local_types: Mapping[str, IntrinsicTypeExpr] | None = None,
    ) -> list[tuple[GuardID, tuple[ScalarConstValue, ...], tuple[OriginID, ...]]]:
        if not self.builder.has_source_node(item_id):
            return []
        item_node = self.builder.source_node(item_id)
        ist = item_node.node_id.structural_path
        itag = str(ist[1]) if len(ist) > 1 else ""
        if itag == "ImpliedDo":
            ido_all = source_implied_do_all_parts(item_node)
            if ido_all is None:
                return []
            var_name, body_ids, start_id, end_id, step_id = ido_all
            b_nodes: tuple[NodeID, ...] = (
                (start_id, end_id, step_id) if step_id is not None else (start_id, end_id)
            )
            out_ido: list[tuple[GuardID, tuple[ScalarConstValue, ...], tuple[OriginID, ...]]] = []
            for cg, bvals, cp in self._cross_eval(
                b_nodes, scope_id, active_guard, local_env=local_env, local_types=local_types
            ):
                sv, ev = bvals[0], bvals[1]
                stv: CONST_VALUE = bvals[2] if len(bvals) == 3 else 1
                if (
                    isinstance(sv, bool)
                    or isinstance(ev, bool)
                    or isinstance(stv, bool)
                    or not (isinstance(sv, int) and isinstance(ev, int) and isinstance(stv, int))
                    or stv == 0
                ):
                    continue
                loop_combos: list[tuple[GuardID, tuple[ScalarConstValue, ...], tuple[OriginID, ...]]] = [
                    (cg, (), (*cp, item_node.origin))
                ]
                cur_idx = sv
                low_v = var_name.lower()
                base_env = dict(local_env) if local_env else {}
                total_steps = 0
                while (stv > 0 and cur_idx <= ev) or (stv < 0 and cur_idx >= ev):
                    total_steps += 1
                    if total_steps > MAX_CONST_ARRAY_ELEMENTS:
                        loop_combos = []
                        break
                    step_env = {**base_env, low_v: cur_idx}
                    for body_id in body_ids:
                        nxt_loop: list[tuple[GuardID, tuple[ScalarConstValue, ...], tuple[OriginID, ...]]] = []
                        for lg, l_elems, lp in loop_combos:
                            for bg, b_elems, bp in self._expand_ctor_item(
                                body_id, scope_id, lg, step_env, local_types=local_types
                            ):
                                if len(l_elems) + len(b_elems) > MAX_CONST_ARRAY_ELEMENTS:
                                    continue
                                ig = self.arena.and_(lg, bg)
                                if self.arena.satisfiable(ig) is not Proof.NO:
                                    nxt_loop.append((ig, (*l_elems, *b_elems), (*lp, *bp)))
                        loop_combos = nxt_loop
                        if not loop_combos:
                            break
                    if not loop_combos:
                        break
                    cur_idx += stv
                out_ido.extend(loop_combos)
            return out_ido
        v_cases = self.eval_const_under_guard(
            item_id, scope_id, active_guard, local_env=local_env, local_types=local_types
        )
        out_v: list[tuple[GuardID, tuple[ScalarConstValue, ...], tuple[OriginID, ...]]] = []
        for vg, vv, vp in v_cases:
            if isinstance(vv, ConstArrayValue):
                out_v.append((vg, vv.elements, vp))
            else:
                out_v.append((vg, (vv,), vp))
        return out_v

    def _resolve_subscript_specs_under_guard(
        self,
        raw_specs: tuple[
            tuple[bool, NodeID | None, NodeID | None, NodeID | None, NodeID | None], ...
        ],
        scope_id: ScopeID,
        active_guard: GuardID,
        node_origin: OriginID,
        *,
        local_env: Mapping[str, ScalarConstValue] | None = None,
    ) -> list[
        tuple[
            GuardID,
            tuple[int | ConstArrayValue | tuple[int | None, int | None, int | None], ...],
            tuple[OriginID, ...],
        ]
    ]:
        combo_specs: list[
            tuple[
                GuardID,
                tuple[int | ConstArrayValue | tuple[int | None, int | None, int | None], ...],
                tuple[OriginID, ...],
            ]
        ] = [(active_guard, (), ())]
        for is_rng, expr_id, lo_id, hi_id, step_id in raw_specs:
            if not is_rng:
                if expr_id is None:
                    return []
                s_cases = self.eval_const_under_guard(
                    expr_id, scope_id, active_guard, local_env=local_env
                )
                nxt: list[
                    tuple[
                        GuardID,
                        tuple[int | ConstArrayValue | tuple[int | None, int | None, int | None], ...],
                        tuple[OriginID, ...],
                    ]
                ] = []
                for cg, specs_t, cp in combo_specs:
                    for sg, sv, sp in s_cases:
                        if isinstance(sv, ConstArrayValue) or (isinstance(sv, int) and not isinstance(sv, bool)):
                            mg = self.arena.and_(cg, sg)
                            if self.arena.satisfiable(mg) is not Proof.NO:
                                nxt.append((mg, (*specs_t, sv), (*cp, *sp)))
                combo_specs = nxt
            else:
                lo_cases: list[tuple[GuardID, int | None, tuple[OriginID, ...]]] = (
                    [
                        (g, v, p)
                        for g, v, p in self.eval_const_under_guard(lo_id, scope_id, active_guard, local_env=local_env)
                        if isinstance(v, int) and not isinstance(v, bool)
                    ]
                    if lo_id is not None
                    else [(active_guard, None, (node_origin,))]
                )
                hi_cases: list[tuple[GuardID, int | None, tuple[OriginID, ...]]] = (
                    [
                        (g, v, p)
                        for g, v, p in self.eval_const_under_guard(hi_id, scope_id, active_guard, local_env=local_env)
                        if isinstance(v, int) and not isinstance(v, bool)
                    ]
                    if hi_id is not None
                    else [(active_guard, None, (node_origin,))]
                )
                st_cases: list[tuple[GuardID, int | None, tuple[OriginID, ...]]] = (
                    [
                        (g, v, p)
                        for g, v, p in self.eval_const_under_guard(step_id, scope_id, active_guard, local_env=local_env)
                        if isinstance(v, int) and not isinstance(v, bool)
                    ]
                    if step_id is not None
                    else [(active_guard, None, (node_origin,))]
                )
                nxt_r: list[
                    tuple[
                        GuardID,
                        tuple[int | ConstArrayValue | tuple[int | None, int | None, int | None], ...],
                        tuple[OriginID, ...],
                    ]
                ] = []
                for cg, specs_t, cp in combo_specs:
                    for lg, lv, lp in lo_cases:
                        for hg, hv, hp in hi_cases:
                            for stg, stv, stp in st_cases:
                                mg = self.arena.and_(cg, lg, hg, stg)
                                if self.arena.satisfiable(mg) is not Proof.NO:
                                    nxt_r.append((mg, (*specs_t, (lv, hv, stv)), (*cp, *lp, *hp, *stp)))
                combo_specs = nxt_r
            if not combo_specs:
                break
        return combo_specs

    def _eval_array_element_or_section_const(
        self,
        base_name: str,
        raw_specs: tuple[
            tuple[bool, NodeID | None, NodeID | None, NodeID | None, NodeID | None], ...
        ],
        node_origin: OriginID,
        scope_id: ScopeID,
        active_guard: GuardID,
        local_env: Mapping[str, ScalarConstValue] | None,
    ) -> list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]]:
        resolved_eids = self._resolve_param_eids(scope_id, base_name.lower(), active_guard)
        if not resolved_eids:
            return []
        arr_cases: list[tuple[GuardID, ConstArrayValue, tuple[OriginID, ...]]] = []
        for dep_g, dep_eid in resolved_eids:
            pv = self.builder.param_value(dep_eid)
            if pv is not None:
                for case in pv.cases:
                    ig = self.arena.and_(active_guard, dep_g, case.guard)
                    if self.arena.satisfiable(ig) is not Proof.NO and isinstance(case.value, ConstArrayValue):
                        arr_cases.append((ig, case.value, case.provenance))
                continue
            spec = self.builder.intrinsic_module_entity(dep_eid)
            if spec is not None and isinstance(spec.const_value, ConstArrayValue):
                ig = self.arena.and_(active_guard, dep_g)
                if self.arena.satisfiable(ig) is not Proof.NO:
                    arr_cases.append((ig, spec.const_value, ()))
        if not arr_cases:
            return []
        out_as: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
        for ig, arr, arr_prov in arr_cases:
            combo_specs = self._resolve_subscript_specs_under_guard(
                raw_specs, scope_id, ig, node_origin, local_env=local_env
            )
            for cg, resolved_specs, cp in combo_specs:
                sub_res = eval_const_array_subscript(arr, resolved_specs)
                if sub_res is not None:
                    out_as.append((cg, sub_res, (*arr_prov, node_origin, *cp)))
        return out_as

    def eval_const_under_guard(
        self,
        node_id: NodeID,
        scope_id: ScopeID,
        active_guard: GuardID,
        *,
        local_env: Mapping[str, ScalarConstValue] | None = None,
        local_types: Mapping[str, IntrinsicTypeExpr] | None = None,
    ) -> list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]]:
        """Evaluate only cases whose values are known to the transpiler."""
        # With deferral disabled, the shared evaluator produces concrete values only.
        return cast("list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]]", self._eval_constant(
            node_id, scope_id, active_guard, local_env=local_env, local_types=local_types,
        ))

    def eval_const_array_shape_under_guard(
        self,
        node_id: NodeID,
        scope_id: ScopeID,
        active_guard: GuardID,
    ) -> list[tuple[GuardID, tuple[int, ...], tuple[OriginID, ...]]]:
        """Return (guard, shape, provenance) for a constant array expression.

        Handles both intrinsic constants (ConstArrayValue) and derived-type
        constants (_ConstStructArray).
        """
        folded = self.eval_const_under_guard(node_id, scope_id, active_guard)
        if folded:
            return [
                (fg, fv.shape, fp)
                for fg, fv, fp in folded
                if isinstance(fv, ConstArrayValue)
            ]
        dfolded = self._eval_derived_const_under_guard(node_id, scope_id, active_guard)
        return [
            (dg, dv.shape, dp)
            for dg, dv, dp in dfolded
            if isinstance(dv, _ConstStructArray)
        ]

    def eval_parameter_initializer(
        self, node_id: NodeID, scope_id: ScopeID, active_guard: GuardID, *,
        allow_macro_operand: bool,
    ) -> Sequence[tuple[GuardID, ParameterValue, tuple[OriginID, ...]]]:
        """Evaluate a PARAMETER initializer, retaining build constants as expressions."""
        return self._eval_constant(
            node_id, scope_id, active_guard, defer=True, allow_macro_operand=allow_macro_operand,
        )

    def _eval_constant(
        self, node_id: NodeID, scope_id: ScopeID, active_guard: GuardID, *,
        local_env: Mapping[str, ScalarConstValue] | None = None,
        local_types: Mapping[str, IntrinsicTypeExpr] | None = None,
        defer: bool = False,
        allow_macro_operand: bool = False,
    ) -> Sequence[tuple[GuardID, ParameterValue, tuple[OriginID, ...]]]:
        if self.arena.satisfiable(active_guard) is Proof.NO:
            return []
        node = self.builder.source_node(node_id)
        st = node.node_id.structural_path
        tag = str(st[1]) if len(st) > 1 else ""
        if tag == "Literal":
            lit_type = source_scalar_str(node, "lit_type").strip().upper()
            if lit_type in ("COMPLEX", "DOUBLE_COMPLEX"):
                comp_nodes = [
                    it.node_id for it in source_field(node, "value") if isinstance(it, SourceChild)
                ]
                if len(comp_nodes) != 2:
                    return []
                rcases = self.eval_const_under_guard(
                    comp_nodes[0], scope_id, active_guard, local_env=local_env, local_types=local_types
                )
                icases = self.eval_const_under_guard(
                    comp_nodes[1], scope_id, active_guard, local_env=local_env, local_types=local_types
                )
                out_cx: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
                for rg, rv, rp in rcases:
                    for ig, iv, ip in icases:
                        inter = self.arena.and_(rg, ig)
                        if (
                            self.arena.satisfiable(inter) is not Proof.NO
                            and isinstance(rv, (int, float, Decimal))
                            and not isinstance(rv, bool)
                            and isinstance(iv, (int, float, Decimal))
                            and not isinstance(iv, bool)
                        ):
                            try:
                                frv = float(rv)
                                fiv = float(iv)
                            except OverflowError:
                                continue
                            if math.isfinite(frv) and math.isfinite(fiv):
                                out_cx.append((inter, complex(frv, fiv), (*rp, *ip, node.origin)))
                return out_cx
            if lit_type in ("REAL", "DOUBLE", "DOUBLE PRECISION"):
                _, eff_rw = self._scope_widths(scope_id)
                kind_syn = source_single_field(node, "kind_syntax")
                if eff_rw >= 16 or (
                    isinstance(kind_syn, SourceLiteralKindSyntax)
                    and kind_syn.form is not SourceLiteralKindForm.NONE
                ):
                    kcases = self.literal_kind_cases(node, scope_id, active_guard)
                    if kcases and any((kw if kw is not None else eff_rw) >= 16 for _, kw, _ in kcases):
                        out_rl_lit: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
                        for kg, kw, kp in kcases:
                            use_ext = (kw if kw is not None else eff_rw) >= 16
                            val_k, _ = eval_literal_value(node, extended_real=use_ext)
                            if val_k is not None:
                                out_rl_lit.append((kg, val_k, kp))
                        return out_rl_lit
            val, _lt = eval_literal_value(node)
            if val is None:
                return []
            return [(active_guard, val, (node.origin,))]
        if tag == "ArrayConstructor":
            ts = source_single_field(node, "type_spec")
            ts_cases: list[tuple[GuardID, IntrinsicTypeExpr | None, tuple[OriginID, ...]]] = (
                [
                    (tg, tt, tp)
                    for tg, tt, tp in self.resolve_type_spec_under_guard(ts.node_id, scope_id, active_guard)
                ]
                if isinstance(ts, SourceChild)
                else [(active_guard, None, (node.origin,))]
            )
            combos_ac: list[tuple[GuardID, list[ScalarConstValue], tuple[OriginID, ...]]] = [
                (active_guard, [], (node.origin,))
            ]
            for val_item in source_field(node, "values"):
                if not isinstance(val_item, SourceChild):
                    continue
                nxt_ac: list[tuple[GuardID, list[ScalarConstValue], tuple[OriginID, ...]]] = []
                for cg, elems, cp in combos_ac:
                    for ig, i_elems, ip in self._expand_ctor_item(
                        val_item.node_id, scope_id, cg, local_env, local_types=local_types
                    ):
                        mg = self.arena.and_(cg, ig)
                        if self.arena.satisfiable(mg) is not Proof.NO:
                            if len(elems) + len(i_elems) <= MAX_CONST_ARRAY_ELEMENTS:
                                nxt_ac.append((mg, [*elems, *i_elems], (*cp, *ip)))
                combos_ac = nxt_ac
                if not combos_ac:
                    return []
            out_ac: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, elems, cp in combos_ac:
                for tg, tspec, tp in ts_cases:
                    mg = self.arena.and_(cg, tg)
                    if self.arena.satisfiable(mg) is Proof.NO:
                        continue
                    if tspec is not None:
                        converted: list[ScalarConstValue] = []
                        bad_cv = False
                        for el in elems:
                            c_el = coerce_scalar_to_type(el, tspec)
                            if c_el is None:
                                bad_cv = True
                                break
                            converted.append(c_el)
                        if bad_cv:
                            continue
                        final_els = tuple(converted)
                    else:
                        final_els = tuple(elems)
                    out_ac.append((
                        mg,
                        ConstArrayValue(shape=(len(final_els),), elements=final_els, lower_bounds=(1,)),
                        (*cp, *tp),
                    ))
            return out_ac
        if tag == "ArrayRef":
            arr_parts = source_array_subscripts(node)
            if arr_parts is not None and arr_parts[0] is not None:
                raw_specs = tuple(
                    (s.is_range, s.expr_node, s.lower_node, s.upper_node, s.step_node)
                    for s in arr_parts[1]
                )
                arr_c = self._eval_array_element_or_section_const(
                    arr_parts[0], raw_specs, node.origin, scope_id, active_guard, local_env
                )
                if arr_c:
                    return arr_c
        sub_parts = source_substring_parts(node)
        if sub_parts is not None:
            base_name, base_target_id, lo_id, hi_id = sub_parts
            str_cases: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            if base_name is not None:
                for c_guard, dep_eid in self._resolve_param_eids(scope_id, base_name.lower(), active_guard):
                    pv = self.builder.param_value(dep_eid)
                    if pv is None:
                        continue
                    for case in pv.cases:
                        inter = self.arena.and_(c_guard, case.guard)
                        if (self.arena.satisfiable(inter) is not Proof.NO
                                and not isinstance(case.value, BuildConstantExpression)):
                            str_cases.append((inter, case.value, (*case.provenance, node.origin)))
            elif base_target_id is not None:
                str_cases = self.eval_const_under_guard(
                    base_target_id, scope_id, active_guard, local_env=local_env, local_types=local_types
                )
            out_sub_c: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for sg, sv, sprov in str_cases:
                if isinstance(sv, str):
                    elem_len_s = len(sv)
                elif isinstance(sv, ConstArrayValue) and all(isinstance(el, str) for el in sv.elements):
                    elem_len_s = len(sv.elements[0]) if (sv.elements and isinstance(sv.elements[0], str)) else 0
                else:
                    continue
                lcases = (
                    self.eval_const_under_guard(
                        lo_id, scope_id, sg, local_env=local_env, local_types=local_types
                    )
                    if lo_id is not None
                    else [(sg, 1, (node.origin,))]
                )
                hcases = (
                    self.eval_const_under_guard(
                        hi_id, scope_id, sg, local_env=local_env, local_types=local_types
                    )
                    if hi_id is not None
                    else [(sg, elem_len_s, sprov)]
                )
                for lg, lv, lp in lcases:
                    if not isinstance(lv, int) or isinstance(lv, bool):
                        continue
                    for hg, hv, hp in hcases:
                        if not isinstance(hv, int) or isinstance(hv, bool):
                            continue
                        ig = self.arena.and_(lg, hg)
                        if self.arena.satisfiable(ig) is Proof.NO:
                            continue
                        if isinstance(sv, str):
                            if lv > hv:
                                sub_val: CONST_VALUE = ""
                            elif 1 <= lv and hv <= len(sv):
                                sub_val = sv[lv - 1 : hv]
                            else:
                                continue
                            out_sub_c.append((ig, sub_val, (*sprov, *lp, *hp, node.origin)))
                        else:
                            if lv > hv:
                                sub_elems = tuple("" for _ in sv.elements)
                            elif 1 <= lv and all(isinstance(el, str) and hv <= len(el) for el in sv.elements):
                                sub_elems = tuple(
                                    el[lv - 1 : hv]
                                    for el in sv.elements
                                    if isinstance(el, str)
                                )
                            else:
                                continue
                            out_sub_c.append((
                                ig,
                                ConstArrayValue(
                                    shape=sv.shape,
                                    elements=sub_elems,
                                    lower_bounds=sv.lower_bounds,
                                ),
                                (*sprov, *lp, *hp, node.origin),
                            ))
            return out_sub_c
        if tag == "Identifier":
            raw = source_scalar_str(node, "name") or source_scalar_str(node, "base_name")
            low = raw.strip().lower()
            if local_env is not None and low in local_env:
                return [(active_guard, local_env[low], (node.origin,))]
            if self.builder.is_macro_operand(node_id):
                return [(active_guard, BuildConstantExpression(node_id), (node.origin,))] if allow_macro_operand else []
            out: list[tuple[GuardID, ParameterValue, tuple[OriginID, ...]]] = []
            for c_guard, dep_eid in self._resolve_param_eids(scope_id, low, active_guard):
                pv = self.builder.param_value(dep_eid)
                if pv is not None:
                    for case in pv.cases:
                        inter = self.arena.and_(c_guard, case.guard)
                        if self.arena.satisfiable(inter) is not Proof.NO:
                            value = case.value
                            if isinstance(value, BuildConstantExpression):
                                if not defer:
                                    continue
                                value = BuildConstantExpression(node_id)
                            out.append((inter, value, (*case.provenance, node.origin)))
                    continue
                spec = self.builder.intrinsic_module_entity(dep_eid)
                if spec is not None and (
                    not spec.is_width_only or spec.entity_name.upper() == "C_LONG_DOUBLE"
                ) and isinstance(
                    spec.const_value, (int, float, bool, str, ConstArrayValue)
                ):
                    im_val = (
                        (16 if self.builder.compiler_for_file(node.origin.file_id).lower() in ("ifort", "ifx") else 10)
                        if spec.entity_name.upper() == "C_LONG_DOUBLE"
                        else spec.const_value
                    )
                    out.append((c_guard, im_val, (node.origin,)))
            return out
        def eval_operand_field(
            val: object,
        ) -> list[tuple[GuardID, ParameterValue, tuple[OriginID, ...]]]:
            if isinstance(val, SourceChild):
                return list(
                    self._eval_constant(
                        val.node_id, scope_id, active_guard,
                        local_env=local_env, local_types=local_types,
                        defer=defer, allow_macro_operand=allow_macro_operand,
                    )
                )
            if isinstance(val, SourceChoice):
                out_c: list[tuple[GuardID, ParameterValue, tuple[OriginID, ...]]] = []
                for alt in val.alternatives:
                    for it in alt.items:
                        if isinstance(it, SourceChild):
                            alt_g = self.arena.and_(active_guard, self.builder.node_guard(it.node_id))
                            if self.arena.satisfiable(alt_g) is Proof.NO:
                                continue
                            out_c.extend(
                                self._eval_constant(
                                    it.node_id, scope_id, alt_g,
                                    local_env=local_env, local_types=local_types,
                                    defer=defer, allow_macro_operand=allow_macro_operand,
                                )
                            )
                        elif isinstance(it, SourceChoice):
                            out_c.extend(eval_operand_field(it))
                return out_c
            return []

        if tag == "UnaryOp":
            op = source_scalar_str(node, "op").strip().upper()
            op_field = source_single_field(node, "operand")
            out_u: list[tuple[GuardID, ParameterValue, tuple[OriginID, ...]]] = []
            for g, v, prov in eval_operand_field(op_field):
                if isinstance(v, BuildConstantExpression):
                    if not is_defined_operator(op):
                        out_u.append((g, BuildConstantExpression(node_id), (*prov, node.origin)))
                    continue
                res = apply_unary_semantic_const(op, v, apply_unary_const)
                if res is not None:
                    out_u.append((g, res, (*prov, node.origin)))
            return out_u
        if tag == "BinaryOp":
            op = source_scalar_str(node, "op").strip().upper()
            left_cases = eval_operand_field(source_single_field(node, "left"))
            right_cases = eval_operand_field(source_single_field(node, "right"))
            if not left_cases or not right_cases:
                return []
            out_b: list[tuple[GuardID, ParameterValue, tuple[OriginID, ...]]] = []
            for lg, lhs, lprov in left_cases:
                for rg, rhs, rprov in right_cases:
                    inter = self.arena.and_(lg, rg)
                    if self.arena.satisfiable(inter) is Proof.NO:
                        continue
                    if isinstance(lhs, BuildConstantExpression) or isinstance(rhs, BuildConstantExpression):
                        if not is_defined_operator(op) and not (
                            isinstance(lhs, ConstArrayValue) or isinstance(rhs, ConstArrayValue)
                        ):
                            out_b.append((inter, BuildConstantExpression(node_id), (*lprov, *rprov, node.origin)))
                        continue
                    res = apply_binary_semantic_const(op, lhs, rhs, apply_binary_const)
                    if res is not None:
                        out_b.append((inter, res, (*lprov, *rprov, node.origin)))
            return out_b
        if tag == "FunctionCall":
            raw_fn = (source_scalar_str(node, "name") or source_scalar_str(node, "base_name")).strip()
            low_fn = raw_fn.lower()
            is_const_arr_fn = (scope_id, low_fn) in self.param_entities_by_key or any(
                isinstance(self.builder.intrinsic_module_entity(de), object)
                and getattr(self.builder.intrinsic_module_entity(de), "kind_category", None) == "kind_array"
                for _, de in self._resolve_param_eids(scope_id, low_fn, active_guard)
            )
            if is_const_arr_fn:
                actuals_f = extract_call_actuals(node)
                raw_specs_f = tuple((False, aid, None, None, None) for _kw, aid in actuals_f)
                return self._eval_array_element_or_section_const(
                    raw_fn, raw_specs_f, node.origin, scope_id, active_guard, local_env
                )
            if (
                not any(a.is_intrinsic for a in self.decls_by_key.get((scope_id, low_fn), ()))
                and self.builder.visible_generics_in_scope(scope_id, low_fn)
            ):
                return []
            folded = self._eval_intrinsic_call(
                node, scope_id, active_guard, local_env=local_env, local_types=local_types,
            )
            if not defer:
                return folded
            return self._retain_build_dependent_call(
                node, folded, scope_id, active_guard,
                local_env=local_env, local_types=local_types,
                allow_macro_operand=allow_macro_operand,
            )
        if tag in ("MemberAccess", "MemberArrayRef"):
            return self._eval_member_const_under_guard(
                node, tag, scope_id, active_guard, local_env=local_env
            )
        return []

    def _retain_build_dependent_call(
        self,
        node: SourceNode,
        folded: Sequence[tuple[GuardID, ParameterValue, tuple[OriginID, ...]]],
        scope_id: ScopeID,
        active_guard: GuardID,
        *,
        local_env: Mapping[str, ScalarConstValue] | None,
        local_types: Mapping[str, IntrinsicTypeExpr] | None,
        allow_macro_operand: bool,
    ) -> Sequence[tuple[GuardID, ParameterValue, tuple[OriginID, ...]]]:
        """Re-attach the build-supplied arm of a deferred elemental constant.

        ``_eval_intrinsic_call`` folds only the cases whose values are known to
        the transpiler: an operand carrying a :class:`BuildConstantExpression`
        (a build-supplied macro) yields no case for that guard, so a fold over
        it silently covers less than the initializer's own guard.  When the
        intrinsic is elemental over constant expressions (F2018 10.1.12), the
        whole call is itself a constant expression for the build-supplied arm
        too; represent that arm as the call's own build constant, guarded by
        the union of the operands' build-supplied regions — the same rule the
        BinaryOp/UnaryOp branches apply to one node.  Lowering then emits the
        call verbatim inside that guard, so the build's macro reaches the C++
        preprocessor exactly as it reached the Fortran build.
        """
        fn_name = self.resolve_intrinsic_call_name(node, scope_id, active_guard)
        if fn_name not in CONSTANT_ELEMENTAL_INTRINSICS:
            return folded
        actuals = extract_call_actuals(node)
        if not actuals:
            return folded
        build_guards: list[GuardID] = []
        for _kw, aid in actuals:
            cases = self._eval_constant(
                aid, scope_id, active_guard, local_env=local_env, local_types=local_types,
                defer=True, allow_macro_operand=allow_macro_operand,
            )
            if not cases:
                return folded
            for cg, cval, _cp in cases:
                if isinstance(cval, ConstArrayValue):
                    # A whole-array operand makes the call a reduction, whose
                    # value the BuildConstantExpression path does not model.
                    return folded
                if isinstance(cval, BuildConstantExpression):
                    build_guards.append(cg)
        if not build_guards:
            return folded
        gap = self.arena.and_(active_guard, self.arena.or_(*build_guards))
        if self.arena.satisfiable(gap) is Proof.NO:
            return folded
        return [*folded, (gap, BuildConstantExpression(node.node_id), (node.origin,))]

