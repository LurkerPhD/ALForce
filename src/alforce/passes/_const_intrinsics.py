"""Intrinsic and shape evaluation mixin for GuardConstEvaluator."""

from __future__ import annotations

from collections.abc import Mapping
import decimal
from decimal import Decimal
from fractions import Fraction
import math
import struct

from alforce.abi.names import default_int_type_name, default_real_type_name
from alforce.hir.guards import Proof
from alforce.hir.semantic_builder import (
    source_scalar_bool,
    source_scalar_str,
    source_single_field,
)
from alforce.hir.semantic_plans import NoShape, ShapeForm, ShapeSpec
from alforce.hir.semantic_values import (
    ConstArrayValue,
    GuardID,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NodeID,
    OriginID,
    ScalarConstValue,
    ScopeID,
)
from alforce.hir.source_model import (
    SourceNode,
    SourceScalarValue,
)
from alforce.intrinsics import (
    ARRAY_TRANSFORM_DUMMY_NAMES,
    ELEMENTAL_INTRINSICS,
    KEYWORD_DUMMY_ORDER,
)
from alforce.kind_defaults import (
    _MODEL_BY_TYPE,
    EXTENDED_REAL_CTX,
    EXTENDED_REAL_MAX,
    fraction_to_extended_real,
    select_char_kind,
    select_kind_from_precision,
    to_extended_real,
)
from alforce.passes.solve_array_const import (
    _prod,
    default_scalar_for_type,
    eval_cshift_const,
    eval_dot_product_const,
    eval_eoshift_const,
    eval_findloc_const,
    eval_matmul_const,
    eval_merge_const,
    eval_minmaxloc_const,
    eval_pack_const,
    eval_reduction_const,
    eval_reshape_const,
    eval_spread_const,
    eval_transfer_bytes_for_const,
    eval_transfer_const,
    eval_transpose_const,
    eval_unpack_const,
)


from alforce.passes._const_helpers import (
    _ConstEvaluatorBase,
    CONST_VALUE,
    _ConstStructArray,
    bind_intrinsic_args,
    char_len_value,
    effective_width,
    extract_call_actuals,
)

def _eval_decimal_unary_math(fn_name: str, val: Decimal) -> Decimal | None:
    """Evaluate SQRT/EXP/LOG/LOG10 in extended-precision Decimal arithmetic."""
    try:
        if fn_name in ("SQRT", "DSQRT"):
            if val < 0:
                return None
            res = EXTENDED_REAL_CTX.sqrt(val)
        elif fn_name in ("EXP", "DEXP"):
            res = EXTENDED_REAL_CTX.exp(val)
        elif fn_name in ("LOG", "ALOG", "DLOG"):
            if val <= 0:
                return None
            res = EXTENDED_REAL_CTX.ln(val)
        elif fn_name in ("LOG10", "ALOG10", "DLOG10"):
            if val <= 0:
                return None
            res = EXTENDED_REAL_CTX.log10(val)
        else:
            return None
    except decimal.DecimalException:
        return None
    if not res.is_finite() or abs(res) > EXTENDED_REAL_MAX:
        return None
    return res


def _eval_decimal_round(fn_name: str, val: Decimal) -> int | Decimal | None:
    """Evaluate FLOOR/CEILING/NINT/ANINT/DNINT on a finite Decimal."""
    if not val.is_finite():
        return None
    if fn_name == "FLOOR":
        return math.floor(val)
    if fn_name == "CEILING":
        return math.ceil(val)
    n = int(val.to_integral_value(rounding=decimal.ROUND_HALF_UP, context=EXTENDED_REAL_CTX))
    return Decimal(n) if fn_name in ("ANINT", "DNINT") else n


def _eval_decimal_binary_fn(fn_name: str, lv: int | float | Decimal, rv: int | float | Decimal) -> Decimal | None:
    """Evaluate MOD/MODULO/SIGN/DIM/DPROD in extended-precision Decimal arithmetic."""
    dl = to_extended_real(lv)
    dr = to_extended_real(rv)
    if dl is None or dr is None:
        return None
    try:
        if fn_name == "MOD":
            if dr == 0:
                return None
            q_mod = abs(dl) // abs(dr)
            if (dl < 0) != (dr < 0):
                q_mod = -q_mod
            res = EXTENDED_REAL_CTX.subtract(dl, EXTENDED_REAL_CTX.multiply(q_mod, dr))
            if res == 0:
                res = Decimal(0).copy_sign(dl)
        elif fn_name == "MODULO":
            if dr == 0:
                return None
            q_flo = math.floor(EXTENDED_REAL_CTX.divide(dl, dr))
            res = EXTENDED_REAL_CTX.subtract(dl, EXTENDED_REAL_CTX.multiply(Decimal(q_flo), dr))
            if res == 0 or res == dr:
                res = Decimal(0).copy_sign(dr)
        elif fn_name == "SIGN":
            res = abs(dl).copy_sign(dr)
        elif fn_name == "DIM":
            diff = EXTENDED_REAL_CTX.subtract(dl, dr)
            res = diff if diff > 0 else Decimal(0)
        elif fn_name == "DPROD":
            res = EXTENDED_REAL_CTX.multiply(dl, dr)
        else:
            return None
    except decimal.DecimalException:
        return None
    if not res.is_finite() or abs(res) > EXTENDED_REAL_MAX:
        return None
    return res


def _cmp_int_pow2(num: int, den: int, exp2: int) -> int:
    """Compare ``num`` against ``den * 2**exp2`` without floating-point rounding."""
    lhs, rhs = (num, den << exp2) if exp2 >= 0 else (num << (-exp2), den)
    return -1 if lhs < rhs else (1 if lhs > rhs else 0)


def _eval_spacing_const(val: ScalarConstValue, width: int) -> float | Decimal | None:
    """Evaluate ``SPACING(val)`` at real byte width ``width`` per F2018 16.9.180."""
    if isinstance(val, bool) or not isinstance(val, (int, float, Decimal)):
        return None
    model = _MODEL_BY_TYPE.get(default_real_type_name(width))
    if model is None:
        return None
    digits, minexp, tiny_val = model.get("DIGITS"), model.get("MINEXPONENT"), model.get("TINY")
    if not isinstance(digits, int) or not isinstance(minexp, int):
        return None
    if width >= 16:
        d0 = to_extended_real(val)
        if d0 is None or not d0.is_finite():
            return None
        if d0 == 0:
            return tiny_val if isinstance(tiny_val, Decimal) else None
        frac = Fraction(abs(d0))
        p_num, q_den = frac.numerator, frac.denominator
        e_bin = p_num.bit_length() - q_den.bit_length()
        while _cmp_int_pow2(p_num, q_den, e_bin) >= 0:
            e_bin += 1
        while _cmp_int_pow2(p_num, q_den, e_bin - 1) < 0:
            e_bin -= 1
        exp_sp = e_bin - digits
        if exp_sp < minexp - 1:
            return tiny_val if isinstance(tiny_val, Decimal) else None
        step = Fraction(1, 1 << (-exp_sp)) if exp_sp < 0 else Fraction(1 << exp_sp, 1)
        return fraction_to_extended_real(step)
    try:
        fx = float(val)
        if width == 4:
            fx = struct.unpack("f", struct.pack("f", fx))[0]
    except OverflowError:
        return None
    if not math.isfinite(fx):
        return None
    if fx == 0.0:
        return tiny_val if isinstance(tiny_val, float) else None
    _, e_bin = math.frexp(fx)
    exp_sp = e_bin - digits
    if exp_sp < minexp - 1:
        return tiny_val if isinstance(tiny_val, float) else None
    return math.ldexp(1.0, exp_sp)


class _ConstIntrinsicsMixin(_ConstEvaluatorBase):
    __slots__ = ()

    def _cross_eval(
        self,
        nodes: tuple[NodeID, ...],
        scope_id: ScopeID,
        active_guard: GuardID,
        *,
        local_env: Mapping[str, ScalarConstValue] | None = None,
        local_types: Mapping[str, IntrinsicTypeExpr] | None = None,
    ) -> list[tuple[GuardID, tuple[CONST_VALUE, ...], tuple[OriginID, ...]]]:
        combos: list[tuple[GuardID, tuple[CONST_VALUE, ...], tuple[OriginID, ...]]] = [
            (active_guard, (), ())
        ]
        for nid in nodes:
            vcases = self.eval_const_under_guard(
                nid, scope_id, active_guard, local_env=local_env, local_types=local_types
            )
            nxt: list[tuple[GuardID, tuple[CONST_VALUE, ...], tuple[OriginID, ...]]] = []
            for cg, cvals, cprov in combos:
                for vg, vval, vprov in vcases:
                    ig = self.arena.and_(cg, vg)
                    if self.arena.satisfiable(ig) is not Proof.NO:
                        nxt.append((ig, (*cvals, vval), (*cprov, *vprov)))
            combos = nxt
            if not combos:
                break
        return combos

    def _eval_entity_shape_cases(
        self,
        node_id: NodeID,
        scope_id: ScopeID,
        active_guard: GuardID,
        *,
        require_const_bounds: bool = True,
    ) -> list[tuple[GuardID, tuple[int, ...], tuple[int, ...], tuple[OriginID, ...]]]:
        """Return (guard, shape_extents, lower_bounds, provenance) for an inquiry operand."""
        node = self.builder.source_node(node_id)
        st = node.node_id.structural_path
        tag = str(st[1]) if len(st) > 1 else ""
        is_paren_shape = source_scalar_bool(node, "parenthesized", False)
        if tag == "Identifier":
            raw = (source_scalar_str(node, "name") or source_scalar_str(node, "base_name")).strip().lower()
            arms = self.decls_by_key.get((scope_id, raw), ())
            if not arms:
                res_im_s = self.builder.resolve_name_in_scope(scope_id, raw, active_guard)
                out_ims: list[tuple[GuardID, tuple[int, ...], tuple[int, ...], tuple[OriginID, ...]]] = []
                for rc_s in res_im_s.cases:
                    im_sp = self.builder.intrinsic_module_entity(rc_s.entity_id)
                    if im_sp is not None and isinstance(im_sp.const_value, ConstArrayValue):
                        g_im_s = self.arena.and_(active_guard, rc_s.guard)
                        if self.arena.satisfiable(g_im_s) is not Proof.NO:
                            out_ims.append((
                                g_im_s,
                                im_sp.const_value.shape,
                                (1,) * len(im_sp.const_value.shape) if is_paren_shape else im_sp.const_value.lower_bounds,
                                (node.origin,),
                            ))
                if out_ims:
                    return out_ims
            if arms:
                eid = arms[0].entity_id
                shp = self.entity_shapes.get(eid)
                if shp is not None:
                    out_es: list[tuple[GuardID, tuple[int, ...], tuple[int, ...], tuple[OriginID, ...]]] = []
                    for case in shp.cases:
                        ig = self.arena.and_(active_guard, case.guard)
                        if self.arena.satisfiable(ig) is Proof.NO:
                            continue
                        if isinstance(case.value, NoShape):
                            out_es.append((ig, (), (), (*case.provenance, node.origin)))
                        elif isinstance(case.value, ShapeSpec):
                            if any(
                                fc.value is ShapeForm.ASSUMED_RANK
                                for fc in case.value.form.cases
                                if self.arena.satisfiable(self.arena.and_(ig, fc.guard)) is not Proof.NO
                            ):
                                continue
                            if not require_const_bounds:
                                rnk = len(case.value.dimensions)
                                out_es.append((ig, (0,) * rnk, (1,) * rnk, (*case.provenance, node.origin)))
                                continue
                            if any(
                                fc.value is not ShapeForm.EXPLICIT_SHAPE
                                for fc in case.value.form.cases
                                if self.arena.satisfiable(self.arena.and_(ig, fc.guard)) is not Proof.NO
                            ) or any(
                                not dim.lower_value.cases or not dim.upper_value.cases
                                for dim in case.value.dimensions
                            ):
                                continue
                            lbs = tuple(
                                next(
                                    (
                                        c.value for c in dim.lower_value.cases
                                        if self.arena.satisfiable(self.arena.and_(ig, c.guard)) is not Proof.NO
                                    ),
                                    1,
                                )
                                for dim in case.value.dimensions
                            )
                            exts = tuple(
                                max(
                                    0,
                                    next(
                                        (
                                            c.value for c in dim.upper_value.cases
                                            if self.arena.satisfiable(self.arena.and_(ig, c.guard)) is not Proof.NO
                                        ),
                                        0,
                                    )
                                    - lb_v
                                    + 1,
                                )
                                for dim, lb_v in zip(case.value.dimensions, lbs)
                            )
                            eff_lbs = (
                                (1,) * len(exts)
                                if is_paren_shape
                                else tuple(1 if ex == 0 else lb for ex, lb in zip(exts, lbs))
                            )
                            out_es.append((ig, exts, eff_lbs, (*case.provenance, node.origin)))
                    if out_es:
                        return out_es
                else:
                    out_decl_s: list[tuple[GuardID, tuple[int, ...], tuple[int, ...], tuple[OriginID, ...]]] = []
                    for d_arm in arms:
                        ig = self.arena.and_(active_guard, d_arm.guard)
                        if self.arena.satisfiable(ig) is Proof.NO:
                            continue
                        if not d_arm.dim_specs:
                            out_decl_s.append((ig, (), (), (d_arm.origin, node.origin)))
                            continue
                        if any(
                            ds.form_hint in ("assumed_shape", "deferred", "assumed_size", "assumed_rank")
                            and not d_arm.is_parameter
                            for ds in d_arm.dim_specs
                        ):
                            continue
                        exts_l: list[int] = []
                        lbs_l: list[int] = []
                        ok_dims = True
                        for ds in d_arm.dim_specs:
                            lb_v = 1
                            if ds.lower_node is not None:
                                lc = self.eval_const_under_guard(ds.lower_node, scope_id, ig)
                                if not lc or not isinstance(lc[0][1], int) or isinstance(lc[0][1], bool):
                                    ok_dims = False
                                    break
                                lb_v = lc[0][1]
                            elif isinstance(ds.lower_scalar, int) and not isinstance(ds.lower_scalar, bool):
                                lb_v = ds.lower_scalar
                            if ds.upper_node is not None:
                                uc = self.eval_const_under_guard(ds.upper_node, scope_id, ig)
                                if not uc or not isinstance(uc[0][1], int) or isinstance(uc[0][1], bool):
                                    ok_dims = False
                                    break
                                ub_v = uc[0][1]
                            elif isinstance(ds.upper_scalar, int) and not isinstance(ds.upper_scalar, bool):
                                ub_v = ds.upper_scalar
                            else:
                                ok_dims = False
                                break
                            ex_v = max(0, ub_v - lb_v + 1)
                            exts_l.append(ex_v)
                            lbs_l.append(1 if (ex_v == 0 or is_paren_shape) else lb_v)
                        if ok_dims:
                            out_decl_s.append((ig, tuple(exts_l), tuple(lbs_l), (d_arm.origin, node.origin)))
                    if out_decl_s:
                        return out_decl_s
        folded = self.eval_const_under_guard(node_id, scope_id, active_guard)
        out_f: list[tuple[GuardID, tuple[int, ...], tuple[int, ...], tuple[OriginID, ...]]] = []
        for fg, fv, fp in folded:
            if isinstance(fv, ConstArrayValue):
                lbs_f = (1,) * len(fv.shape) if is_paren_shape else fv.lower_bounds
                out_f.append((fg, fv.shape, lbs_f, (*fp, node.origin)))
            else:
                out_f.append((fg, (), (), (*fp, node.origin)))
        if out_f:
            return out_f
        dfolded = self._eval_derived_const_under_guard(node_id, scope_id, active_guard)
        for dg, dv, dp in dfolded:
            if isinstance(dv, _ConstStructArray):
                lbs_d = (1,) * len(dv.shape) if is_paren_shape else dv.lower_bounds
                out_f.append((dg, dv.shape, lbs_d, (*dp, node.origin)))
            else:
                out_f.append((dg, (), (), (*dp, node.origin)))
        return out_f

    def _eval_elemental_call(
        self,
        fn_name: str,
        node: SourceNode,
        actuals: list[tuple[str | None, NodeID]],
        scope_id: ScopeID,
        active_guard: GuardID,
        local_env: Mapping[str, ScalarConstValue] | None,
    ) -> list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]]:
        """Lift a scalar intrinsic call element-wise when any operand is a ConstArrayValue."""
        if fn_name in ("INDEX", "SCAN", "VERIFY"):
            sec_key = "substring" if fn_name == "INDEX" else "set"
            bound_isv, _ = bind_intrinsic_args(actuals, ("string", sec_key, "back", "kind"))
            if "string" not in bound_isv or sec_key not in bound_isv:
                return []
            arg_nodes: tuple[NodeID, ...] = (
                (bound_isv["string"], bound_isv[sec_key], bound_isv["back"])
                if "back" in bound_isv
                else (bound_isv["string"], bound_isv[sec_key])
            )
        else:
            arg_nodes = tuple(nid for _kw, nid in actuals)
        if not arg_nodes:
            return []
        combos = self._cross_eval(arg_nodes, scope_id, active_guard, local_env=local_env)
        if not any(isinstance(v, ConstArrayValue) for _g, vals, _p in combos for v in vals):
            return []
        out_el: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
        for cg, vals, cp in combos:
            arrays = [v for v in vals if isinstance(v, ConstArrayValue)]
            if not arrays:
                continue
            ref_shape = arrays[0].shape
            if any(a.shape != ref_shape for a in arrays):
                continue
            total = len(arrays[0].elements)
            res_elems: list[ScalarConstValue] = []
            failed = False
            for elem_i in range(total):
                s_vals = tuple(
                    v.elements[elem_i] if isinstance(v, ConstArrayValue) else v
                    for v in vals
                )
                s_res = self._eval_scalar_intrinsic_vals(
                    fn_name, s_vals, node, actuals, scope_id, cg
                )
                if s_res is None:
                    failed = True
                    break
                res_elems.append(s_res)
            if not failed:
                out_el.append((
                    cg,
                    ConstArrayValue(
                        shape=ref_shape,
                        elements=tuple(res_elems),
                        lower_bounds=(1,) * len(ref_shape),
                    ),
                    (*cp, node.origin),
                ))
        return out_el

    def _eval_scalar_intrinsic_vals(
        self,
        fn_name: str,
        vals: tuple[ScalarConstValue, ...],
        node: SourceNode,
        actuals: list[tuple[str | None, NodeID]],
        scope_id: ScopeID,
        active_guard: GuardID,
    ) -> ScalarConstValue | None:
        eff_iw, eff_rw = self._scope_widths(scope_id)
        if fn_name in ("ABS", "IABS", "DABS", "CABS", "CDABS") and len(vals) == 1:
            v0 = vals[0]
            if isinstance(v0, Decimal):
                return abs(v0)
            return abs(v0) if not isinstance(v0, bool) and isinstance(v0, (int, float, complex)) else None
        if fn_name in ("INT", "IFIX", "IDINT", "REAL", "DBLE", "SNGL", "FLOAT") and vals:
            v0 = vals[0]
            if isinstance(v0, bool) or not isinstance(v0, (int, float, Decimal, complex)):
                return None
            sr = v0.real if isinstance(v0, complex) else v0
            if fn_name in ("INT", "IFIX", "IDINT"):
                if isinstance(sr, Decimal) and not sr.is_finite():
                    return None
                return int(sr)
            t_res_s = self.infer_call_type_cases(fn_name, actuals, scope_id, active_guard, node.origin)
            target_ws = effective_width(t_res_s[0][1], eff_iw, eff_rw) if t_res_s else (8 if fn_name == "DBLE" else eff_rw)
            if target_ws >= 16:
                return to_extended_real(sr)
            try:
                f_sr = float(sr)
            except OverflowError:
                return None
            return f_sr if math.isfinite(f_sr) else None
        if fn_name in ("SQRT", "DSQRT", "EXP", "DEXP", "LOG", "ALOG", "DLOG", "LOG10", "ALOG10", "DLOG10") and len(vals) == 1:
            v0 = vals[0]
            if isinstance(v0, Decimal):
                return _eval_decimal_unary_math(fn_name, v0)
            if not isinstance(v0, bool) and isinstance(v0, (int, float)):
                fv = float(v0)
                if fn_name in ("SQRT", "DSQRT"):
                    return math.sqrt(fv) if fv >= 0.0 else None
                if fn_name in ("EXP", "DEXP"):
                    return math.exp(fv)
                if fn_name in ("LOG", "ALOG", "DLOG"):
                    return math.log(fv) if fv > 0.0 else None
                return math.log10(fv) if fv > 0.0 else None
            return None
        if fn_name in ("SIN", "DSIN", "COS", "DCOS", "TAN", "DTAN", "COTAN", "DCOTAN", "ASIN", "DASIN", "ACOS", "DACOS", "ATAN", "DATAN", "SINH", "DSINH", "COSH", "DCOSH", "TANH", "DTANH") and len(vals) == 1:
            v0 = vals[0]
            if not isinstance(v0, bool) and isinstance(v0, (int, float, Decimal)):
                try:
                    fx = float(v0)
                except OverflowError:
                    return None
                res_t: float | None = None
                if fn_name in ("SIN", "DSIN"):
                    res_t = math.sin(fx)
                elif fn_name in ("COS", "DCOS"):
                    res_t = math.cos(fx)
                elif fn_name in ("TAN", "DTAN"):
                    res_t = math.tan(fx)
                elif fn_name in ("COTAN", "DCOTAN"):
                    tan_v = math.tan(fx)
                    if tan_v != 0.0:
                        res_t = 1.0 / tan_v
                elif fn_name in ("ASIN", "DASIN") and -1.0 <= fx <= 1.0:
                    res_t = math.asin(fx)
                elif fn_name in ("ACOS", "DACOS") and -1.0 <= fx <= 1.0:
                    res_t = math.acos(fx)
                elif fn_name in ("ATAN", "DATAN"):
                    res_t = math.atan(fx)
                elif fn_name in ("SINH", "DSINH"):
                    res_t = math.sinh(fx)
                elif fn_name in ("COSH", "DCOSH"):
                    res_t = math.cosh(fx)
                elif fn_name in ("TANH", "DTANH"):
                    res_t = math.tanh(fx)
                if res_t is None or not math.isfinite(res_t):
                    return None
                return to_extended_real(res_t) if isinstance(v0, Decimal) else res_t
            return None
        if fn_name in ("ATAN2", "DATAN2") or (fn_name == "ATAN" and len(vals) == 2):
            if len(vals) == 2:
                v0, v1 = vals[0], vals[1]
                if not isinstance(v0, bool) and not isinstance(v1, bool) and isinstance(v0, (int, float, Decimal)) and isinstance(v1, (int, float, Decimal)):
                    try:
                        res_a2 = math.atan2(float(v0), float(v1))
                    except OverflowError:
                        return None
                    return to_extended_real(res_a2) if (isinstance(v0, Decimal) or isinstance(v1, Decimal)) else res_a2
            return None
        if fn_name in ("SIND", "COSD", "TAND", "ATAND") and len(vals) == 1:
            v0 = vals[0]
            if not isinstance(v0, bool) and isinstance(v0, (int, float, Decimal)):
                try:
                    fx = float(v0)
                except OverflowError:
                    return None
                if fn_name == "ATAND":
                    res_d = math.degrees(math.atan(fx))
                else:
                    rad = math.radians(fx)
                    if fn_name == "SIND":
                        res_d = math.sin(rad)
                    elif fn_name == "COSD":
                        res_d = math.cos(rad)
                    else:
                        res_d = math.tan(rad)
                return to_extended_real(res_d) if isinstance(v0, Decimal) else res_d
            return None
        if fn_name == "SPACING" and len(vals) == 1 and actuals:
            tcases_sp = self.infer_expr_type_under_guard(actuals[0][1], scope_id, active_guard)
            if tcases_sp and tcases_sp[0][1].category is IntrinsicCategory.REAL:
                w_sp = effective_width(tcases_sp[0][1], eff_iw, eff_rw)
                return _eval_spacing_const(vals[0], w_sp)
            return None
        if fn_name in ("MASKL", "MASKR", "POPCNT", "POPPAR", "LEADZ", "TRAILZ") and vals:
            v0 = vals[0]
            if isinstance(v0, int) and not isinstance(v0, bool):
                tcases_m = (
                    self.infer_call_type_cases(fn_name, actuals, scope_id, active_guard, node.origin)
                    if fn_name in ("MASKL", "MASKR")
                    else (
                        self.infer_expr_type_under_guard(actuals[0][1], scope_id, active_guard)
                        if actuals
                        else []
                    )
                )
                bits = (
                    effective_width(tcases_m[0][1], eff_iw, eff_rw) * 8
                    if tcases_m
                    else eff_iw * 8
                )
                mask = (1 << bits) - 1
                sign_bit = 1 << (bits - 1)
                def _to_s(u: int) -> int:
                    u &= mask
                    return u - (1 << bits) if (u & sign_bit) else u
                if fn_name == "MASKL":
                    if 0 <= v0 <= bits:
                        return _to_s(0 if v0 == 0 else ((mask << (bits - v0)) & mask))
                elif fn_name == "MASKR":
                    if 0 <= v0 <= bits:
                        return _to_s((1 << v0) - 1)
                elif fn_name == "POPCNT":
                    return (v0 & mask).bit_count()
                elif fn_name == "POPPAR":
                    return (v0 & mask).bit_count() & 1
                elif fn_name == "LEADZ":
                    u = v0 & mask
                    return bits if u == 0 else (bits - u.bit_length())
                elif fn_name == "TRAILZ":
                    u = v0 & mask
                    return bits if u == 0 else (u & -u).bit_length() - 1
            return None
        if fn_name in ("ADJUSTL", "ADJUSTR") and len(vals) == 1:
            v0 = vals[0]
            if isinstance(v0, str):
                return (
                    v0.lstrip(" ").ljust(len(v0), " ")
                    if fn_name == "ADJUSTL"
                    else v0.rstrip(" ").rjust(len(v0), " ")
                )
            return None
        if fn_name in ("LEN_TRIM", "TRIM") and vals:
            v0 = vals[0]
            if isinstance(v0, str):
                trimmed = v0.rstrip(" ")
                return len(trimmed) if fn_name == "LEN_TRIM" else trimmed
            return None
        if fn_name == "REPEAT" and len(vals) == 2:
            sv, nv = vals[0], vals[1]
            if isinstance(sv, str) and isinstance(nv, int) and not isinstance(nv, bool) and nv >= 0:
                return sv * nv
            return None
        if fn_name in ("CHAR", "ACHAR") and vals:
            v0 = vals[0]
            if isinstance(v0, int) and not isinstance(v0, bool) and 0 <= v0 <= 255:
                return chr(v0)
            return None
        if fn_name in ("ICHAR", "IACHAR") and vals:
            v0 = vals[0]
            if isinstance(v0, str) and v0:
                return ord(v0[0])
            return None
        if fn_name in ("FLOOR", "CEILING", "NINT", "ANINT", "DNINT") and vals:
            v0 = vals[0]
            if isinstance(v0, bool) or not isinstance(v0, (int, float, Decimal)):
                return None
            if isinstance(v0, Decimal):
                return _eval_decimal_round(fn_name, v0)
            x = float(v0)
            if fn_name == "FLOOR":
                return math.floor(x)
            if fn_name == "CEILING":
                return math.ceil(x)
            n = int(x + 0.5) if x >= 0 else int(x - 0.5)
            return float(n) if fn_name in ("ANINT", "DNINT") else n
        if fn_name == "MOD" and len(vals) == 2:
            lv, rv = vals[0], vals[1]
            if isinstance(lv, bool) or isinstance(rv, bool) or rv == 0:
                return None
            if isinstance(lv, int) and isinstance(rv, int):
                q = abs(lv) // abs(rv)
                t = -q if (lv < 0) != (rv < 0) else q
                return lv - t * rv
            if isinstance(lv, Decimal) or isinstance(rv, Decimal):
                if isinstance(lv, (int, float, Decimal)) and isinstance(rv, (int, float, Decimal)):
                    return _eval_decimal_binary_fn("MOD", lv, rv)
                return None
            if isinstance(lv, (int, float)) and isinstance(rv, (int, float)):
                return math.fmod(float(lv), float(rv))
        if fn_name in ("INDEX", "SCAN", "VERIFY") and len(vals) in (2, 3):
            sv, pv = vals[0], vals[1]
            if isinstance(sv, str) and isinstance(pv, str):
                back_flag = False
                if len(vals) == 3:
                    if not isinstance(vals[2], bool):
                        return None
                    back_flag = vals[2]
                if fn_name == "INDEX":
                    if pv == "":
                        return len(sv) + 1 if back_flag else 1
                    pos0 = sv.rfind(pv) if back_flag else sv.find(pv)
                    return pos0 + 1 if pos0 >= 0 else 0
                if fn_name == "SCAN":
                    idxs = [i + 1 for i, ch in enumerate(sv) if ch in pv]
                    return (idxs[-1] if back_flag else idxs[0]) if idxs else 0
                idxs = [i + 1 for i, ch in enumerate(sv) if ch not in pv]
                return (idxs[-1] if back_flag else idxs[0]) if idxs else 0
        if fn_name in ("MIN", "MAX", "MIN0", "MAX0", "AMIN1", "AMAX1", "DMIN1", "DMAX1") and len(vals) >= 2:
            if all(isinstance(v, str) for v in vals) and fn_name in ("MIN", "MAX"):
                svals = [str(v) for v in vals]
                width_mm = max(len(s) for s in svals)
                best = (
                    min(svals, key=lambda s: s.ljust(width_mm))
                    if fn_name == "MIN"
                    else max(svals, key=lambda s: s.ljust(width_mm))
                )
                return best.ljust(width_mm)
            if all(isinstance(v, (int, float, Decimal)) and not isinstance(v, bool) for v in vals):
                nvals = [v for v in vals if isinstance(v, (int, float, Decimal))]
                has_dec = any(isinstance(v, Decimal) for v in nvals)
                has_flt = any(isinstance(v, float) for v in nvals)
                picked = min(nvals) if "MIN" in fn_name else max(nvals)  # type: ignore[type-var]
                if has_dec:
                    return to_extended_real(picked)
                return float(picked) if has_flt else picked
            return None
        if fn_name in ("ISHFT", "ISHFTC") and len(vals) in (2, 3):
            ivals = [v for v in vals if isinstance(v, int) and not isinstance(v, bool)]
            if len(ivals) != len(vals):
                return None
            iv0 = ivals[0]
            sh0 = ivals[1]
            tcases_s = self.infer_expr_type_under_guard(actuals[0][1], scope_id, active_guard) if actuals else []
            bits = effective_width(tcases_s[0][1], eff_iw, eff_rw) * 8 if tcases_s else eff_iw * 8
            mask = (1 << bits) - 1
            sign_bit = 1 << (bits - 1)
            ua = iv0 & mask
            if fn_name == "ISHFT":
                if abs(sh0) >= bits:
                    res_u = 0
                elif sh0 >= 0:
                    res_u = (ua << sh0) & mask
                else:
                    res_u = ua >> (-sh0)
            else:
                sz = ivals[2] if len(ivals) == 3 else bits
                if sz <= 0 or sz > bits:
                    return None
                sub_mask = (1 << sz) - 1
                low_bits = ua & sub_mask
                high_bits = ua & ~sub_mask & mask
                s_rot = sh0 % sz
                rot_bits = ((low_bits << s_rot) | (low_bits >> (sz - s_rot))) & sub_mask if s_rot else low_bits
                res_u = (high_bits | rot_bits) & mask
            return res_u - (1 << bits) if (res_u & sign_bit) else res_u
        _ = (node, actuals, scope_id, active_guard)
        return None

    def resolve_intrinsic_call_name(
        self,
        node: SourceNode,
        scope_id: ScopeID,
        active_guard: GuardID,
    ) -> str:
        """The uppercase intrinsic name a call node invokes.

        A source name that resolves to a declared INTRINSIC entity takes that
        entity's name (so an ``INTRINSIC :: max`` declaration is honored);
        anything else keeps its own spelling.  Shared by the folder and the
        deferred evaluator so both agree on which intrinsic is being called.
        """
        fn_name = (
            source_scalar_str(node, "name") or source_scalar_str(node, "base_name")
        ).strip().upper()
        if fn_name:
            res_sc = self.builder.resolve_name_in_scope(scope_id, fn_name.lower(), active_guard)
            for rc_sc in res_sc.cases:
                eid_sc = rc_sc.entity_id
                ename_sc = self.builder.entity_name(eid_sc).strip().lower()
                earms_sc = self.decls_by_key.get((eid_sc.scope, ename_sc), ())
                if (
                    earms_sc
                    and any(a.is_intrinsic for a in earms_sc)
                    and not any(a.is_external or a.dim_specs for a in earms_sc)
                ):
                    fn_name = ename_sc.upper()
                    break
        return fn_name

    def _eval_intrinsic_call(
        self,
        node: SourceNode,
        scope_id: ScopeID,
        active_guard: GuardID,
        *,
        local_env: Mapping[str, ScalarConstValue] | None = None,
        local_types: Mapping[str, IntrinsicTypeExpr] | None = None,
    ) -> list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]]:
        eff_iw, eff_rw = self._scope_widths(scope_id)
        fn_name = self.resolve_intrinsic_call_name(node, scope_id, active_guard)
        actuals = extract_call_actuals(node)
        if fn_name in ("STORAGE_SIZE", "SIZEOF", "C_SIZEOF"):
            bname_sz = "a" if fn_name == "STORAGE_SIZE" else "x"
            sz_pnames = ("a", "kind") if fn_name == "STORAGE_SIZE" else ("x",)
            bound_sz, _ = bind_intrinsic_args(actuals, sz_pnames)
            if bname_sz not in bound_sz and actuals:
                bound_sz[bname_sz] = actuals[0][1]
            if bname_sz not in bound_sz:
                return []
            target_nid = bound_sz[bname_sz]
            eb_cases = self._eval_operand_byte_size(target_nid, scope_id, active_guard)
            if not eb_cases:
                return []
            if fn_name == "STORAGE_SIZE":
                return [(eg, ebytes * 8, (*eprov, node.origin)) for eg, ebytes, eprov in eb_cases]
            scases_sz = self._eval_entity_shape_cases(target_nid, scope_id, active_guard)
            if not scases_sz:
                return [(eg, ebytes, (*eprov, node.origin)) for eg, ebytes, eprov in eb_cases]
            out_sz: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for eg, ebytes, eprov in eb_cases:
                for sg, sext, _slbs, sprov in scases_sz:
                    ig = self.arena.and_(eg, sg)
                    if self.arena.satisfiable(ig) is not Proof.NO:
                        cnt_sz = _prod(sext) if sext else 1
                        out_sz.append((ig, ebytes * cnt_sz, (*eprov, *sprov, node.origin)))
            return out_sz
        if fn_name in ("SIZE", "SHAPE", "LBOUND", "UBOUND", "RANK"):
            if fn_name == "RANK":
                bound_rk, _ = bind_intrinsic_args(actuals, ("array",))
                if "array" not in bound_rk:
                    return []
                scases = self._eval_entity_shape_cases(
                    bound_rk["array"], scope_id, active_guard, require_const_bounds=False
                )
                return [(sg, len(ext), (*sp, node.origin)) for sg, ext, _lb, sp in scases]
            if fn_name == "SHAPE":
                bound_sh, _ = bind_intrinsic_args(actuals, ("source", "kind"))
                if "source" not in bound_sh:
                    return []
                scases = self._eval_entity_shape_cases(bound_sh["source"], scope_id, active_guard)
                return [
                    (
                        sg,
                        ConstArrayValue(shape=(len(ext),), elements=ext, lower_bounds=(1,)),
                        (*sp, node.origin),
                    )
                    for sg, ext, _lb, sp in scases
                ]
            bound_iq, _ = bind_intrinsic_args(actuals, ("array", "dim", "kind"))
            if "array" not in bound_iq:
                return []
            scases = self._eval_entity_shape_cases(bound_iq["array"], scope_id, active_guard)
            out_iq: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            if "dim" in bound_iq:
                dcases = self.eval_const_under_guard(
                    bound_iq["dim"], scope_id, active_guard, local_env=local_env
                )
                for sg, ext, lbs, sp in scases:
                    for dg, dv, dp in dcases:
                        if not isinstance(dv, int) or isinstance(dv, bool):
                            continue
                        ig = self.arena.and_(sg, dg)
                        if self.arena.satisfiable(ig) is Proof.NO:
                            continue
                        if not (1 <= dv <= len(ext)):
                            continue
                        di = dv - 1
                        if fn_name == "SIZE":
                            out_iq.append((ig, ext[di], (*sp, *dp, node.origin)))
                        elif fn_name == "LBOUND":
                            out_iq.append((ig, lbs[di], (*sp, *dp, node.origin)))
                        else:
                            ub_v = 0 if ext[di] == 0 else (lbs[di] + ext[di] - 1)
                            out_iq.append((ig, ub_v, (*sp, *dp, node.origin)))
                return out_iq
            for sg, ext, lbs, sp in scases:
                if fn_name == "SIZE":
                    tot = 1
                    for d in ext:
                        tot *= d
                    out_iq.append((sg, tot, (*sp, node.origin)))
                elif fn_name == "LBOUND":
                    out_iq.append((
                        sg,
                        ConstArrayValue(shape=(len(ext),), elements=lbs, lower_bounds=(1,)),
                        (*sp, node.origin),
                    ))
                else:
                    ubs = tuple(0 if e == 0 else (lb + e - 1) for e, lb in zip(ext, lbs))
                    out_iq.append((
                        sg,
                        ConstArrayValue(shape=(len(ext),), elements=ubs, lower_bounds=(1,)),
                        (*sp, node.origin),
                    ))
            return out_iq
        if fn_name == "RESHAPE":
            bound_r, _ = bind_intrinsic_args(actuals, ("source", "shape", "pad", "order"))
            if "source" not in bound_r or "shape" not in bound_r:
                return []
            order_keys = [k for k in ("source", "shape", "pad", "order") if k in bound_r]
            out_rs: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, vals, cp in self._cross_eval(
                tuple(bound_r[k] for k in order_keys), scope_id, active_guard, local_env=local_env
            ):
                kmap = dict(zip(order_keys, vals))
                sv, shv = kmap["source"], kmap["shape"]
                pv = kmap.get("pad")
                ov = kmap.get("order")
                if not isinstance(sv, ConstArrayValue) or not isinstance(shv, ConstArrayValue):
                    continue
                if pv is not None and not isinstance(pv, ConstArrayValue):
                    continue
                if ov is not None and not isinstance(ov, ConstArrayValue):
                    continue
                rval = eval_reshape_const(sv, shv, pv, ov)
                if rval is not None:
                    out_rs.append((cg, rval, (*cp, node.origin)))
            return out_rs
        if fn_name == "TRANSPOSE":
            bound_tr, _ = bind_intrinsic_args(actuals, ("matrix",))
            if "matrix" not in bound_tr:
                return []
            return [
                (cg, res_tr, (*cp, node.origin))
                for cg, (mv,), cp in self._cross_eval((bound_tr["matrix"],), scope_id, active_guard, local_env=local_env)
                if isinstance(mv, ConstArrayValue) and (res_tr := eval_transpose_const(mv)) is not None
            ]
        if fn_name in (
            "SUM", "PRODUCT", "MINVAL", "MAXVAL", "ANY", "ALL", "COUNT",
            "IALL", "IANY", "IPARITY", "PARITY", "NORM2",
        ):
            rd_names = (
                ("mask", "dim")
                if fn_name == "PARITY"
                else ("array", "dim")
                if fn_name == "NORM2"
                else KEYWORD_DUMMY_ORDER[fn_name][0]
            )
            bound_red, _ = bind_intrinsic_args(actuals, rd_names)
            arr_k = "mask" if fn_name in ("ANY", "ALL", "COUNT", "PARITY") else "array"
            if arr_k not in bound_red:
                return []
            if (
                fn_name in ("SUM", "PRODUCT", "MINVAL", "MAXVAL", "IALL", "IANY", "IPARITY")
                and "dim" in bound_red
                and "mask" not in bound_red
                and not any(kw == "dim" for kw, _ in actuals)
                and len(actuals) > 1
                and actuals[1][0] is None
            ):
                d_types = self.infer_expr_type_under_guard(bound_red["dim"], scope_id, active_guard)
                if d_types and d_types[0][1].category is IntrinsicCategory.LOGICAL:
                    bound_red["mask"] = bound_red["dim"]
                    del bound_red["dim"]
            eval_keys: list[str] = [arr_k]
            if "dim" in bound_red:
                eval_keys.append("dim")
            if arr_k != "mask" and "mask" in bound_red:
                eval_keys.append("mask")
            out_red: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, vals, cp in self._cross_eval(
                tuple(bound_red[k] for k in eval_keys), scope_id, active_guard, local_env=local_env
            ):
                red_map: dict[str, CONST_VALUE] = dict(zip(eval_keys, vals))
                av = red_map[arr_k]
                if not isinstance(av, ConstArrayValue):
                    continue
                dv_raw = red_map.get("dim")
                dim_red_val: int | None = None
                if dv_raw is not None:
                    if not isinstance(dv_raw, int) or isinstance(dv_raw, bool):
                        continue
                    dim_red_val = dv_raw
                mv = red_map.get("mask") if arr_k != "mask" else None
                el_t_cases = self.infer_expr_type_under_guard(bound_red[arr_k], scope_id, cg)
                el_t = el_t_cases[0][1] if el_t_cases else None
                folded_r = eval_reduction_const(
                    fn_name, av, dim_red_val, mv,
                    elem_type=el_t, int_w=eff_iw, real_w=eff_rw,
                )
                if folded_r is not None:
                    out_red.append((cg, folded_r, (*cp, node.origin)))
            return out_red
        if fn_name in ("MINLOC", "MAXLOC", "FINDLOC"):
            rd_loc = KEYWORD_DUMMY_ORDER[fn_name][0]
            bound_loc, _ = bind_intrinsic_args(actuals, rd_loc)
            if "array" not in bound_loc or (fn_name == "FINDLOC" and "value" not in bound_loc):
                return []
            dim_pos = 2 if fn_name == "FINDLOC" else 1
            if (
                "dim" in bound_loc
                and "mask" not in bound_loc
                and not any(kw == "dim" for kw, _ in actuals)
                and len(actuals) > dim_pos
                and actuals[dim_pos][0] is None
            ):
                d_types = self.infer_expr_type_under_guard(bound_loc["dim"], scope_id, active_guard)
                if d_types and d_types[0][1].category is IntrinsicCategory.LOGICAL:
                    bound_loc["mask"] = bound_loc["dim"]
                    del bound_loc["dim"]
            loc_keys = [k for k in ("array", "value", "dim", "mask", "back") if k in bound_loc]
            out_loc: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, vals, cp in self._cross_eval(
                tuple(bound_loc[k] for k in loc_keys), scope_id, active_guard, local_env=local_env
            ):
                lmap: dict[str, CONST_VALUE] = dict(zip(loc_keys, vals))
                av = lmap["array"]
                if not isinstance(av, ConstArrayValue):
                    continue
                dv_raw = lmap.get("dim")
                dim_lv: int | None = None
                if dv_raw is not None:
                    if not isinstance(dv_raw, int) or isinstance(dv_raw, bool):
                        continue
                    dim_lv = dv_raw
                bk_raw = lmap.get("back")
                back_flag = bool(bk_raw) if isinstance(bk_raw, bool) else False
                if bk_raw is not None and not isinstance(bk_raw, bool):
                    continue
                if fn_name == "FINDLOC":
                    tgt_v = lmap["value"]
                    if isinstance(tgt_v, ConstArrayValue):
                        continue
                    res_loc = eval_findloc_const(av, tgt_v, dim_lv, lmap.get("mask"), back=back_flag)
                else:
                    res_loc = eval_minmaxloc_const(fn_name, av, dim_lv, lmap.get("mask"), back=back_flag)
                if res_loc is not None:
                    out_loc.append((cg, res_loc, (*cp, node.origin)))
            return out_loc
        if fn_name == "TRANSFER":
            bound_trf, _ = bind_intrinsic_args(actuals, ("source", "mold", "size"))
            if "source" not in bound_trf or "mold" not in bound_trf:
                return []
            def _eval_tr_raw_bytes(src_nid: NodeID, cg_in: GuardID) -> list[tuple[GuardID, bytes, tuple[OriginID, ...]]]:
                if self.builder.has_source_node(src_nid):
                    sn_s = self.builder.source_node(src_nid)
                    st_s = sn_s.node_id.structural_path
                    if len(st_s) > 1 and str(st_s[1]) == "FunctionCall":
                        fn_s = (source_scalar_str(sn_s, "name") or source_scalar_str(sn_s, "base_name")).strip().upper()
                        if fn_s == "TRANSFER":
                            in_acts = extract_call_actuals(sn_s)
                            in_trf, _ = bind_intrinsic_args(in_acts, ("source", "mold", "size"))
                            if "source" in in_trf and "mold" in in_trf and "size" not in in_trf:
                                in_mold_tc = self.infer_expr_type_under_guard(in_trf["mold"], scope_id, cg_in)
                                in_mold_sc = self._eval_entity_shape_cases(in_trf["mold"], scope_id, cg_in)
                                if in_mold_tc:
                                    mt_i = in_mold_tc[0][1]
                                    from alforce.passes.solve_array_const import _elem_byte_size
                                    m_sz = _elem_byte_size(mt_i, eff_iw, eff_rw)
                                    if m_sz is not None:
                                        is_scalar_mold = not in_mold_sc or len(in_mold_sc[0][1]) == 0
                                        if is_scalar_mold:
                                            return [
                                                (ig, rb[:m_sz].ljust(m_sz, b"\x00"), (*ip, sn_s.origin))
                                                for ig, rb, ip in _eval_tr_raw_bytes(in_trf["source"], cg_in)
                                            ]
                                        return [
                                            (
                                                ig,
                                                rb.ljust(max(1, (len(rb) + m_sz - 1) // m_sz) * m_sz, b"\x00"),
                                                (*ip, sn_s.origin),
                                            )
                                            for ig, rb, ip in _eval_tr_raw_bytes(in_trf["source"], cg_in)
                                        ]
                out_rb: list[tuple[GuardID, bytes, tuple[OriginID, ...]]] = []
                for ig, iv, ip in self.eval_const_under_guard(src_nid, scope_id, cg_in, local_env=local_env):
                    s_tc = self.infer_expr_type_under_guard(src_nid, scope_id, ig)
                    packed = eval_transfer_bytes_for_const(iv, s_tc[0][1] if s_tc else None, eff_iw, eff_rw)
                    if packed is not None:
                        out_rb.append((ig, packed, ip))
                if not out_rb:
                    for dg, dval, dprov in self._eval_derived_const_under_guard(
                        src_nid, scope_id, cg_in, local_env=local_env
                    ):
                        packed_dt = self._pack_const_struct_bytes(dval, eff_iw, eff_rw, dg)
                        if packed_dt is not None:
                            out_rb.append((dg, packed_dt, dprov))
                return out_rb

            size_cases: list[tuple[GuardID, int | None, tuple[OriginID, ...]]] = (
                [
                    (sg, sv, sp)
                    for sg, sv, sp in self.eval_const_under_guard(bound_trf["size"], scope_id, active_guard, local_env=local_env)
                    if isinstance(sv, int) and not isinstance(sv, bool)
                ]
                if "size" in bound_trf
                else [(active_guard, None, ())]
            )
            out_trf: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for rg, rbytes, rprov in _eval_tr_raw_bytes(bound_trf["source"], active_guard):
                for sg, sz_v, sprov in size_cases:
                    cg = self.arena.and_(rg, sg)
                    if self.arena.satisfiable(cg) is Proof.NO:
                        continue
                    mold_tc = self.infer_expr_type_under_guard(bound_trf["mold"], scope_id, cg)
                    if not mold_tc:
                        continue
                    mold_sc = self._eval_entity_shape_cases(bound_trf["mold"], scope_id, cg)
                    mold_rk = len(mold_sc[0][1]) if mold_sc else 0
                    tr_res = eval_transfer_const(
                        None,
                        mold_tc[0][1],
                        mold_rk,
                        sz_v,
                        int_w=eff_iw,
                        real_w=eff_rw,
                        raw_source_bytes=rbytes,
                    )
                    if tr_res is not None:
                        out_trf.append((cg, tr_res, (*rprov, *sprov, node.origin)))
            return out_trf
        if fn_name in ("DOT_PRODUCT", "MATMUL"):
            dnames = ("vector_a", "vector_b") if fn_name == "DOT_PRODUCT" else ("matrix_a", "matrix_b")
            bound_dm, _ = bind_intrinsic_args(actuals, dnames)
            if dnames[0] not in bound_dm or dnames[1] not in bound_dm:
                return []
            out_dm_c: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (v0, v1), cp in self._cross_eval(
                (bound_dm[dnames[0]], bound_dm[dnames[1]]), scope_id, active_guard, local_env=local_env
            ):
                if isinstance(v0, ConstArrayValue) and isinstance(v1, ConstArrayValue):
                    res_dm = (
                        eval_dot_product_const(v0, v1)
                        if fn_name == "DOT_PRODUCT"
                        else eval_matmul_const(v0, v1)
                    )
                    if res_dm is not None:
                        out_dm_c.append((cg, res_dm, (*cp, node.origin)))
            return out_dm_c
        if fn_name in ("PACK", "UNPACK", "CSHIFT", "EOSHIFT", "SPREAD"):
            pnames = tuple(d.lower() for d in ARRAY_TRANSFORM_DUMMY_NAMES.get(fn_name, ("source", "dim", "ncopies")))
            if fn_name == "SPREAD":
                pnames = ("source", "dim", "ncopies")
            bound_tr2, _ = bind_intrinsic_args(actuals, pnames)
            present_k = [k for k in pnames if k in bound_tr2]
            out_tr2: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, vals, cp in self._cross_eval(
                tuple(bound_tr2[k] for k in present_k), scope_id, active_guard, local_env=local_env
            ):
                tr_map: dict[str, CONST_VALUE] = dict(zip(present_k, vals))
                res_tr2: CONST_VALUE | None = None
                if fn_name == "PACK" and isinstance(tr_map.get("array"), ConstArrayValue) and "mask" in tr_map:
                    vv = tr_map.get("vector")
                    if vv is None or isinstance(vv, ConstArrayValue):
                        res_tr2 = eval_pack_const(tr_map["array"], tr_map["mask"], vv)  # type: ignore[arg-type]
                elif fn_name == "UNPACK" and isinstance(tr_map.get("vector"), ConstArrayValue) and isinstance(tr_map.get("mask"), ConstArrayValue) and "field" in tr_map:
                    res_tr2 = eval_unpack_const(tr_map["vector"], tr_map["mask"], tr_map["field"])  # type: ignore[arg-type]
                elif fn_name == "CSHIFT" and isinstance(tr_map.get("array"), ConstArrayValue) and "shift" in tr_map:
                    dv_cs = tr_map.get("dim", 1)
                    if isinstance(dv_cs, int) and not isinstance(dv_cs, bool):
                        res_tr2 = eval_cshift_const(tr_map["array"], tr_map["shift"], dv_cs)  # type: ignore[arg-type]
                elif fn_name == "EOSHIFT" and isinstance(tr_map.get("array"), ConstArrayValue) and "shift" in tr_map:
                    arr_eo = tr_map["array"]
                    dv_eo = tr_map.get("dim", 1)
                    if isinstance(dv_eo, int) and not isinstance(dv_eo, bool):
                        tcases_eo = self.infer_expr_type_under_guard(bound_tr2["array"], scope_id, cg)
                        def_el = default_scalar_for_type(tcases_eo[0][1]) if tcases_eo else 0
                        res_tr2 = eval_eoshift_const(
                            arr_eo, tr_map["shift"], tr_map.get("boundary"), dv_eo, def_el  # type: ignore[arg-type]
                        )
                elif fn_name == "SPREAD" and "source" in tr_map and "dim" in tr_map and "ncopies" in tr_map:
                    dm_sp, nc_sp = tr_map["dim"], tr_map["ncopies"]
                    if isinstance(dm_sp, int) and not isinstance(dm_sp, bool) and isinstance(nc_sp, int) and not isinstance(nc_sp, bool):
                        res_tr2 = eval_spread_const(tr_map["source"], dm_sp, nc_sp)
                if res_tr2 is not None:
                    out_tr2.append((cg, res_tr2, (*cp, node.origin)))
            return out_tr2
        if fn_name == "KIND":
            if len(actuals) != 1:
                return []
            tcases = self.infer_expr_type_under_guard(
                actuals[0][1], scope_id, active_guard, local_types=local_types
            )
            return [
                (tg, effective_width(tt, eff_iw, eff_rw), (*tp, node.origin))
                for tg, tt, tp in tcases
            ]
        if fn_name == "BIT_SIZE":
            if len(actuals) != 1:
                return []
            tcases = self.infer_expr_type_under_guard(
                actuals[0][1], scope_id, active_guard, local_types=local_types
            )
            return [
                (tg, effective_width(tt, eff_iw, eff_rw) * 8, (*tp, node.origin))
                for tg, tt, tp in tcases
                if tt.category is IntrinsicCategory.INTEGER
            ]
        if fn_name in (
            "HUGE",
            "TINY",
            "EPSILON",
            "DIGITS",
            "PRECISION",
            "RANGE",
            "RADIX",
            "MINEXPONENT",
            "MAXEXPONENT",
        ):
            if len(actuals) != 1:
                return []
            tcases = self.infer_expr_type_under_guard(
                actuals[0][1], scope_id, active_guard, local_types=local_types
            )
            out_m: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for tg, tt, tp in tcases:
                w = effective_width(tt, eff_iw, eff_rw)
                mkey = (
                    default_int_type_name(w)
                    if tt.category is IntrinsicCategory.INTEGER
                    else default_real_type_name(w)
                    if tt.category in (IntrinsicCategory.REAL, IntrinsicCategory.COMPLEX)
                    and (tt.category is IntrinsicCategory.REAL or fn_name in ("PRECISION", "RANGE", "RADIX"))
                    else ""
                )
                model = _MODEL_BY_TYPE.get(mkey)
                if model is not None and fn_name in model:
                    out_m.append((tg, model[fn_name], (*tp, node.origin)))
            return out_m
        if fn_name == "SELECTED_INT_KIND":
            bound, _ = bind_intrinsic_args(actuals, ("r",))
            if "r" not in bound:
                return []
            out_si: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (rv,), cp in self._cross_eval((bound["r"],), scope_id, active_guard):
                if isinstance(rv, int) and not isinstance(rv, bool):
                    res = select_kind_from_precision("SELECTED_INT_KIND", rv)
                    if res is not None:
                        out_si.append((cg, res, (*cp, node.origin)))
            return out_si
        if fn_name == "SELECTED_REAL_KIND":
            bound, _ = bind_intrinsic_args(actuals, ("p", "r", "radix"))
            if not any(k in bound for k in ("p", "r", "radix")):
                return []
            ordered_keys = [k for k in ("p", "r", "radix") if k in bound]
            nodes = tuple(bound[k] for k in ordered_keys)
            out_sr: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, vals, cp in self._cross_eval(nodes, scope_id, active_guard):
                int_kw: dict[str, int] = {}
                bad_sr = False
                for key_k, val_v in zip(ordered_keys, vals):
                    if not isinstance(val_v, int) or isinstance(val_v, bool):
                        bad_sr = True
                        break
                    int_kw[key_k] = val_v
                if bad_sr:
                    continue
                rad = int_kw.get("radix")
                if rad is not None and rad != 2:
                    out_sr.append((cg, -5, (*cp, node.origin)))
                    continue
                p_arg = int_kw.get("p", 0)
                r_arg = int_kw.get("r")
                res = select_kind_from_precision("SELECTED_REAL_KIND", p_arg, r_arg)
                if res is not None:
                    out_sr.append((cg, res, (*cp, node.origin)))
            return out_sr
        if fn_name == "SELECTED_CHAR_KIND":
            bound, _ = bind_intrinsic_args(actuals, ("name",))
            if "name" not in bound:
                return []
            out_sc: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (nv,), cp in self._cross_eval((bound["name"],), scope_id, active_guard):
                if isinstance(nv, str):
                    res = select_char_kind(nv)
                    if res is not None:
                        out_sc.append((cg, res, (*cp, node.origin)))
            return out_sc
        if fn_name == "LEN":
            bound, _ = bind_intrinsic_args(actuals, ("string", "kind"))
            if "string" not in bound:
                return []
            s_id = bound["string"]
            tcases = self.infer_expr_type_under_guard(
                s_id, scope_id, active_guard, local_types=local_types
            )
            out_len: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for tg, tt, tp in tcases:
                if tt.category is IntrinsicCategory.CHARACTER:
                    clen_v = char_len_value(tt)
                    if clen_v is not None:
                        out_len.append((tg, clen_v, (*tp, node.origin)))
            if out_len:
                return out_len
            for cg, (sv,), cp in self._cross_eval(
                (s_id,), scope_id, active_guard, local_env=local_env, local_types=local_types
            ):
                if isinstance(sv, str):
                    out_len.append((cg, len(sv), (*cp, node.origin)))
            return out_len
        if fn_name in ("LEN_TRIM", "TRIM"):
            bound, _ = bind_intrinsic_args(actuals, ("string", "kind"))
            if "string" not in bound:
                return []
            out_tr: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (sv,), cp in self._cross_eval((bound["string"],), scope_id, active_guard, local_env=local_env):
                if isinstance(sv, str):
                    trimmed = sv.rstrip(" ")
                    out_tr.append((
                        cg,
                        len(trimmed) if fn_name == "LEN_TRIM" else trimmed,
                        (*cp, node.origin),
                    ))
                elif isinstance(sv, ConstArrayValue) and fn_name in ("LEN_TRIM", "TRIM"):
                    el_lt = self._eval_elemental_call(fn_name, node, actuals, scope_id, cg, local_env)
                    if el_lt:
                        return el_lt
            return out_tr
        if fn_name == "REPEAT":
            bound, _ = bind_intrinsic_args(actuals, ("string", "ncopies"))
            if "string" not in bound or "ncopies" not in bound:
                return []
            out_rp: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (sv, nv), cp in self._cross_eval(
                (bound["string"], bound["ncopies"]), scope_id, active_guard, local_env=local_env
            ):
                if isinstance(sv, str) and isinstance(nv, int) and not isinstance(nv, bool) and nv >= 0:
                    out_rp.append((cg, sv * nv, (*cp, node.origin)))
            return out_rp
        if fn_name in ("CHAR", "ACHAR"):
            bound, _ = bind_intrinsic_args(actuals, ("i", "kind"))
            if "i" not in bound:
                return []
            out_ch: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (iv,), cp in self._cross_eval((bound["i"],), scope_id, active_guard, local_env=local_env):
                if isinstance(iv, int) and not isinstance(iv, bool) and 0 <= iv <= 255:
                    out_ch.append((cg, chr(iv), (*cp, node.origin)))
            return out_ch
        if fn_name in ("ICHAR", "IACHAR"):
            bound, _ = bind_intrinsic_args(actuals, ("c", "kind"))
            if "c" not in bound:
                return []
            out_ic: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (cv,), cp in self._cross_eval((bound["c"],), scope_id, active_guard, local_env=local_env):
                if isinstance(cv, str) and cv:
                    out_ic.append((cg, ord(cv[0]), (*cp, node.origin)))
            return out_ic
        if fn_name == "NEW_LINE":
            return [(active_guard, "\n", (node.origin,))]
        def _is_boz_arg(nid: NodeID) -> bool:
            if not self.builder.has_source_node(nid):
                return False
            sn = self.builder.source_node(nid)
            sp = sn.node_id.structural_path
            if len(sp) <= 1 or str(sp[1]) != "Literal":
                return False
            rf = source_single_field(sn, "raw")
            return (
                isinstance(rf, SourceScalarValue)
                and isinstance(rf.value, str)
                and rf.value.strip().lower().startswith(("0x", "0b", "0o"))
            )

        if fn_name in ("INT", "IFIX", "IDINT", "INT1", "INT2", "INT4", "INT8", "REAL", "DBLE", "SNGL", "FLOAT"):
            bound, _ = bind_intrinsic_args(actuals, ("a", "kind"))
            if "a" not in bound:
                return []
            a_is_boz = _is_boz_arg(bound["a"])
            t_res_c = self.infer_call_type_cases(fn_name, actuals, scope_id, active_guard, node.origin)
            default_w = 8 if fn_name in ("DBLE", "INT8") else (4 if fn_name in ("SNGL", "INT4") else (eff_iw if fn_name in ("INT", "IFIX", "IDINT") else eff_rw))
            width_arms: list[tuple[GuardID, int, tuple[OriginID, ...]]] = (
                [(tg, effective_width(tt, eff_iw, eff_rw), tp) for tg, tt, tp in t_res_c]
                if t_res_c
                else [(active_guard, default_w, ())]
            )
            out_cv: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (av,), cp in self._cross_eval((bound["a"],), scope_id, active_guard, local_env=local_env):
                if isinstance(av, bool) or not isinstance(av, (int, float, Decimal, complex)):
                    continue
                for tg, target_w, tp in width_arms:
                    ig = self.arena.and_(cg, tg)
                    if self.arena.satisfiable(ig) is Proof.NO:
                        continue
                    if a_is_boz and isinstance(av, int):
                        if fn_name in ("INT", "IFIX", "IDINT", "INT1", "INT2", "INT4", "INT8"):
                            bmask = (1 << (target_w * 8)) - 1
                            uv = av & bmask
                            sbit = 1 << (target_w * 8 - 1)
                            res_v: CONST_VALUE = uv - (1 << (target_w * 8)) if (uv & sbit) else uv
                        else:
                            sz_f = 8 if target_w >= 8 else 4
                            b_raw = (av & ((1 << (sz_f * 8)) - 1)).to_bytes(sz_f, "little", signed=False)
                            res_v = struct.unpack("<d" if sz_f == 8 else "<f", b_raw)[0]
                        out_cv.append((ig, res_v, (*cp, *tp, node.origin)))
                        continue
                    scalar_real = av.real if isinstance(av, complex) else av
                    if fn_name in ("INT", "IFIX", "IDINT", "INT1", "INT2", "INT4", "INT8"):
                        if isinstance(scalar_real, Decimal) and not scalar_real.is_finite():
                            continue
                        res_v = int(scalar_real)
                    elif target_w >= 16:
                        res_d = to_extended_real(scalar_real)
                        if res_d is None:
                            continue
                        res_v = res_d
                    else:
                        try:
                            f_rv = float(scalar_real)
                        except OverflowError:
                            continue
                        if not math.isfinite(f_rv):
                            continue
                        res_v = f_rv
                    out_cv.append((ig, res_v, (*cp, *tp, node.origin)))
            return out_cv
        if fn_name in ("CMPLX", "DCMPLX", "COMPLEX"):
            bound, _ = bind_intrinsic_args(actuals, ("x", "y", "kind"))
            if "x" not in bound:
                return []
            cx_nodes: tuple[NodeID, ...] = (bound["x"], bound["y"]) if "y" in bound else (bound["x"],)
            t_res_cx = self.infer_call_type_cases(fn_name, actuals, scope_id, active_guard, node.origin)
            bw_cx = 8 if (fn_name == "DCMPLX" or (t_res_cx and effective_width(t_res_cx[0][1], eff_iw, eff_rw) >= 8)) else 4
            def _boz_flt(nid: NodeID, val: CONST_VALUE) -> float | None:
                if _is_boz_arg(nid) and isinstance(val, int) and not isinstance(val, bool):
                    b_raw = (val & ((1 << (bw_cx * 8)) - 1)).to_bytes(bw_cx, "little", signed=False)
                    return float(struct.unpack("<d" if bw_cx == 8 else "<f", b_raw)[0])
                if not isinstance(val, bool) and isinstance(val, (int, float, Decimal)):
                    try:
                        fv_cx = float(val)
                    except OverflowError:
                        return None
                    return fv_cx if math.isfinite(fv_cx) else None
                return None
            out_cx: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, vals, cp in self._cross_eval(cx_nodes, scope_id, active_guard, local_env=local_env):
                xv = vals[0]
                if "y" in bound and len(vals) >= 2:
                    rx = _boz_flt(bound["x"], xv)
                    ry = _boz_flt(bound["y"], vals[1])
                    if rx is None or ry is None:
                        continue
                    out_cx.append((cg, complex(rx, ry), (*cp, node.origin)))
                else:
                    if isinstance(xv, complex):
                        out_cx.append((cg, xv, (*cp, node.origin)))
                    else:
                        rx = _boz_flt(bound["x"], xv)
                        if rx is not None:
                            out_cx.append((cg, complex(rx, 0.0), (*cp, node.origin)))
            return out_cx
        if fn_name in ("AIMAG", "DIMAG", "CONJG", "DCONJG"):
            if len(actuals) != 1:
                return []
            out_ci: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (zv,), cp in self._cross_eval((actuals[0][1],), scope_id, active_guard):
                if isinstance(zv, complex):
                    res_z: CONST_VALUE = (
                        float(zv.imag)
                        if fn_name in ("AIMAG", "DIMAG")
                        else complex(zv.real, -zv.imag)
                    )
                    out_ci.append((cg, res_z, (*cp, node.origin)))
            return out_ci
        if fn_name in ("ABS", "IABS", "DABS", "CABS", "CDABS"):
            if len(actuals) != 1:
                return []
            out_ab: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (av,), cp in self._cross_eval((actuals[0][1],), scope_id, active_guard):
                if isinstance(av, bool):
                    continue
                if isinstance(av, Decimal):
                    out_ab.append((cg, abs(av), (*cp, node.origin)))
                elif isinstance(av, (int, float, complex)):
                    out_ab.append((cg, abs(av), (*cp, node.origin)))
            return out_ab
        if fn_name in ("FLOOR", "CEILING", "NINT", "ANINT", "DNINT"):
            if not actuals:
                return []
            out_rn: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (av,), cp in self._cross_eval((actuals[0][1],), scope_id, active_guard):
                if isinstance(av, bool) or not isinstance(av, (int, float, Decimal)):
                    continue
                if isinstance(av, Decimal):
                    res_rn = _eval_decimal_round(fn_name, av)
                    if res_rn is not None:
                        out_rn.append((cg, res_rn, (*cp, node.origin)))
                    continue
                x = float(av)
                if fn_name == "FLOOR":
                    out_rn.append((cg, math.floor(x), (*cp, node.origin)))
                elif fn_name == "CEILING":
                    out_rn.append((cg, math.ceil(x), (*cp, node.origin)))
                else:
                    n = int(x + 0.5) if x >= 0 else int(x - 0.5)
                    out_rn.append((
                        cg,
                        float(n) if fn_name in ("ANINT", "DNINT") else n,
                        (*cp, node.origin),
                    ))
            return out_rn
        if fn_name in ("MOD", "MODULO", "SIGN", "DIM", "DPROD"):
            if len(actuals) != 2:
                return []
            out_b2: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            def _f32(x: float) -> float:
                return struct.unpack("f", struct.pack("f", x))[0]
            t_b2 = self.infer_call_type_cases(fn_name, actuals, scope_id, active_guard, node.origin)
            rw_b2 = effective_width(t_b2[0][1], eff_iw, eff_rw) if t_b2 else eff_rw
            for cg, (lv, rv), cp in self._cross_eval((actuals[0][1], actuals[1][1]), scope_id, active_guard, local_env=local_env):
                if isinstance(lv, bool) or isinstance(rv, bool):
                    continue
                if not (isinstance(lv, (int, float, Decimal)) and isinstance(rv, (int, float, Decimal))):
                    continue
                if isinstance(lv, Decimal) or isinstance(rv, Decimal):
                    res_db2 = _eval_decimal_binary_fn(fn_name, lv, rv)
                    if res_db2 is not None:
                        out_b2.append((cg, res_db2, (*cp, node.origin)))
                    continue
                if fn_name == "MOD":
                    if rv == 0:
                        continue
                    if isinstance(lv, int) and isinstance(rv, int):
                        q = abs(lv) // abs(rv)
                        t = -q if (lv < 0) != (rv < 0) else q
                        out_b2.append((cg, lv - t * rv, (*cp, node.origin)))
                    else:
                        fx, fy = (
                            (_f32(float(lv)), _f32(float(rv)))
                            if rw_b2 <= 4
                            else (float(lv), float(rv))
                        )
                        rm = math.fmod(fx, fy)
                        if rm == 0.0:
                            rm = math.copysign(0.0, fx)
                        out_b2.append((cg, _f32(rm) if rw_b2 <= 4 else rm, (*cp, node.origin)))
                elif fn_name == "MODULO":
                    if rv == 0:
                        continue
                    if isinstance(lv, int) and isinstance(rv, int):
                        out_b2.append((cg, lv % rv, (*cp, node.origin)))
                    else:
                        fx, fy = (
                            (_f32(float(lv)), _f32(float(rv)))
                            if rw_b2 <= 4
                            else (float(lv), float(rv))
                        )
                        rm = math.fmod(fx, fy)
                        if rm == 0.0:
                            rm = math.copysign(0.0, fy)
                        elif (rm < 0.0) != (fy < 0.0):
                            rm = rm + fy
                            if rw_b2 <= 4:
                                rm = _f32(rm)
                            if rm == 0.0 or rm == fy:
                                rm = math.copysign(0.0, fy)
                        out_b2.append((cg, _f32(rm) if rw_b2 <= 4 else rm, (*cp, node.origin)))
                elif fn_name == "SIGN":
                    neg_r = (
                        (math.copysign(1.0, rv) < 0.0)
                        if isinstance(rv, float)
                        else (rv < 0)
                    )
                    if isinstance(lv, float) or isinstance(rv, float):
                        sgn_f = math.copysign(abs(float(lv)), -1.0 if neg_r else 1.0)
                        out_b2.append((cg, _f32(sgn_f) if rw_b2 <= 4 else sgn_f, (*cp, node.origin)))
                    else:
                        mag_i = abs(lv)
                        out_b2.append((cg, -mag_i if neg_r else mag_i, (*cp, node.origin)))
                elif fn_name == "DIM":
                    diff = lv - rv
                    out_b2.append((
                        cg,
                        diff if diff > 0 else (0 if isinstance(diff, int) else 0.0),
                        (*cp, node.origin),
                    ))
                else:
                    out_b2.append((cg, float(lv) * float(rv), (*cp, node.origin)))
            return out_b2
        if fn_name in ("BGE", "BGT", "BLE", "BLT"):
            if len(actuals) != 2:
                return []
            bits_b = eff_iw * 8
            mask_b = (1 << bits_b) - 1
            out_cmp_b: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (lv, rv), cp in self._cross_eval((actuals[0][1], actuals[1][1]), scope_id, active_guard, local_env=local_env):
                if isinstance(lv, int) and not isinstance(lv, bool) and isinstance(rv, int) and not isinstance(rv, bool):
                    ul, ur = lv & mask_b, rv & mask_b
                    ok_b = (
                        ul >= ur
                        if fn_name == "BGE"
                        else ul > ur
                        if fn_name == "BGT"
                        else ul <= ur
                        if fn_name == "BLE"
                        else ul < ur
                    )
                    out_cmp_b.append((cg, ok_b, (*cp, node.origin)))
            return out_cmp_b
        if fn_name in ELEMENTAL_INTRINSICS or fn_name in ("MIN", "MAX", "MIN0", "MAX0", "AMIN1", "AMAX1", "DMIN1", "DMAX1", "ISHFT", "ISHFTC"):
            el_lift = self._eval_elemental_call(fn_name, node, actuals, scope_id, active_guard, local_env)
            if el_lift:
                return el_lift
        if fn_name in (
            "ATAN2", "DATAN2", "ASIN", "DASIN", "ACOS", "DACOS", "ATAN", "DATAN",
            "SINH", "DSINH", "COSH", "DCOSH", "TANH", "DTANH", "SIND", "COSD", "TAND", "ATAND",
            "MASKL", "MASKR", "POPCNT", "POPPAR", "LEADZ", "TRAILZ", "SPACING",
        ):
            v_nodes = tuple(nid for kw, nid in actuals if kw != "kind")
            if fn_name in ("MASKL", "MASKR", "POPCNT", "POPPAR", "LEADZ", "TRAILZ"):
                v_nodes = (actuals[0][1],) if actuals else ()
            out_sfn: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, vals, cp in self._cross_eval(v_nodes, scope_id, active_guard, local_env=local_env):
                if not any(isinstance(v, ConstArrayValue) for v in vals):
                    res_s = self._eval_scalar_intrinsic_vals(
                        fn_name,
                        tuple(v for v in vals if not isinstance(v, ConstArrayValue)),
                        node,
                        actuals,
                        scope_id,
                        cg,
                    )
                    if res_s is not None:
                        out_sfn.append((cg, res_s, (*cp, node.origin)))
            return out_sfn
        if fn_name in ("MIN", "MAX", "MIN0", "MAX0", "AMIN1", "AMAX1", "DMIN1", "DMAX1"):
            if len(actuals) < 2:
                return []
            nodes = tuple(n for _k, n in actuals)
            out_mm: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, vals, cp in self._cross_eval(nodes, scope_id, active_guard):
                if all(isinstance(v, str) for v in vals) and fn_name in ("MIN", "MAX"):
                    svals = [str(v) for v in vals]
                    width = max(len(s) for s in svals)
                    best = (
                        min(svals, key=lambda s: s.ljust(width))
                        if fn_name == "MIN"
                        else max(svals, key=lambda s: s.ljust(width))
                    )
                    out_mm.append((cg, best.ljust(width), (*cp, node.origin)))
                elif all(isinstance(v, (int, float, Decimal)) and not isinstance(v, bool) for v in vals):
                    nvals = [v for v in vals if isinstance(v, (int, float, Decimal))]
                    has_dec = any(isinstance(v, Decimal) for v in nvals)
                    has_flt = any(isinstance(v, float) for v in nvals)
                    picked: int | float | Decimal = nvals[0]
                    is_min = "MIN" in fn_name
                    for cand_n in nvals[1:]:
                        if (cand_n < picked) if is_min else (cand_n > picked):
                            picked = cand_n
                    if has_dec:
                        d_picked = to_extended_real(picked)
                        if d_picked is not None:
                            out_mm.append((cg, d_picked, (*cp, node.origin)))
                    else:
                        out_mm.append((cg, float(picked) if has_flt else picked, (*cp, node.origin)))
            return out_mm
        if fn_name in ("IAND", "IOR", "IEOR", "ISHFT", "NOT"):
            nodes = tuple(n for _k, n in actuals)
            if not nodes:
                return []
            tcases = self.infer_expr_type_under_guard(nodes[0], scope_id, active_guard)
            bit_combos: list[tuple[GuardID, tuple[CONST_VALUE, ...], int, tuple[OriginID, ...]]] = []
            for cg, vals, cp in self._cross_eval(nodes, scope_id, active_guard):
                for tg, tt, tp in tcases:
                    ig = self.arena.and_(cg, tg)
                    if self.arena.satisfiable(ig) is not Proof.NO:
                        bit_combos.append((
                            ig,
                            vals,
                            effective_width(tt, eff_iw, eff_rw) * 8,
                            (*cp, *tp),
                        ))
            out_bit: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for ig, vals, bits, prov in bit_combos:
                bit_ints = [
                    v for v in vals if isinstance(v, int) and not isinstance(v, bool)
                ]
                if len(bit_ints) != len(vals):
                    continue
                mask = (1 << bits) - 1
                sign_bit = 1 << (bits - 1)

                def _to_signed(u: int) -> int:
                    u &= mask
                    return u - (1 << bits) if (u & sign_bit) else u

                if fn_name == "NOT" and len(bit_ints) == 1:
                    out_bit.append((ig, _to_signed(~bit_ints[0]), (*prov, node.origin)))
                elif len(bit_ints) == 2:
                    a, b = bit_ints[0], bit_ints[1]
                    if fn_name == "IAND":
                        out_bit.append((ig, _to_signed(a & b), (*prov, node.origin)))
                    elif fn_name == "IOR":
                        out_bit.append((ig, _to_signed(a | b), (*prov, node.origin)))
                    elif fn_name == "IEOR":
                        out_bit.append((ig, _to_signed(a ^ b), (*prov, node.origin)))
                    elif fn_name == "ISHFT":
                        ua = a & mask
                        shifted = ((ua << b) & mask) if b >= 0 else (ua >> (-b))
                        out_bit.append((ig, _to_signed(shifted), (*prov, node.origin)))
            return out_bit
        if fn_name == "MERGE":
            bound, _ = bind_intrinsic_args(actuals, ("tsource", "fsource", "mask"))
            if not all(k in bound for k in ("tsource", "fsource", "mask")):
                return []
            out_mg: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (tv, fv, mv), cp in self._cross_eval(
                (bound["tsource"], bound["fsource"], bound["mask"]),
                scope_id,
                active_guard,
                local_env=local_env,
            ):
                res_mg = eval_merge_const(tv, fv, mv)
                if res_mg is not None:
                    out_mg.append((cg, res_mg, (*cp, node.origin)))
            return out_mg
        if fn_name in ("SQRT", "DSQRT", "EXP", "DEXP", "LOG", "ALOG", "DLOG", "LOG10", "ALOG10", "DLOG10", "SIN", "DSIN", "COS", "DCOS", "TAN", "DTAN", "COTAN", "DCOTAN"):
            el_m = self._eval_elemental_call(fn_name, node, actuals, scope_id, active_guard, local_env)
            if el_m:
                return el_m
            if len(actuals) == 1:
                out_mth: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
                for cg, (v0,), cp in self._cross_eval((actuals[0][1],), scope_id, active_guard, local_env=local_env):
                    if not isinstance(v0, ConstArrayValue):
                        r_mth = self._eval_scalar_intrinsic_vals(fn_name, (v0,), node, actuals, scope_id, cg)
                        if r_mth is not None:
                            out_mth.append((cg, r_mth, (*cp, node.origin)))
                return out_mth
            return []
        if fn_name in ("ADJUSTL", "ADJUSTR"):
            bound, _ = bind_intrinsic_args(actuals, ("string",))
            if "string" not in bound:
                return []
            out_adj: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, (sv,), cp in self._cross_eval(
                (bound["string"],), scope_id, active_guard, local_env=local_env
            ):
                if isinstance(sv, str):
                    res_adj = (
                        sv.lstrip(" ").ljust(len(sv), " ")
                        if fn_name == "ADJUSTL"
                        else sv.rstrip(" ").rjust(len(sv), " ")
                    )
                    out_adj.append((cg, res_adj, (*cp, node.origin)))
            return out_adj
        if fn_name in ("INDEX", "SCAN", "VERIFY"):
            el_isv = self._eval_elemental_call(fn_name, node, actuals, scope_id, active_guard, local_env)
            if el_isv:
                return el_isv
            sec_key = "substring" if fn_name == "INDEX" else "set"
            bound, _ = bind_intrinsic_args(actuals, ("string", sec_key, "back", "kind"))
            if "string" not in bound or sec_key not in bound:
                return []
            eval_nodes: tuple[NodeID, ...] = (
                (bound["string"], bound[sec_key], bound["back"])
                if "back" in bound
                else (bound["string"], bound[sec_key])
            )
            out_isv: list[tuple[GuardID, CONST_VALUE, tuple[OriginID, ...]]] = []
            for cg, vals, cp in self._cross_eval(
                eval_nodes, scope_id, active_guard, local_env=local_env
            ):
                sv, pv = vals[0], vals[1]
                if not isinstance(sv, str) or not isinstance(pv, str):
                    continue
                back_flag = False
                if len(vals) >= 3:
                    if not isinstance(vals[2], bool):
                        continue
                    back_flag = vals[2]
                if fn_name == "INDEX":
                    if pv == "":
                        res_pos = len(sv) + 1 if back_flag else 1
                    else:
                        pos0 = sv.rfind(pv) if back_flag else sv.find(pv)
                        res_pos = pos0 + 1 if pos0 >= 0 else 0
                elif fn_name == "SCAN":
                    indices = [i + 1 for i, ch in enumerate(sv) if ch in pv]
                    res_pos = (indices[-1] if back_flag else indices[0]) if indices else 0
                else:
                    indices = [i + 1 for i, ch in enumerate(sv) if ch not in pv]
                    res_pos = (indices[-1] if back_flag else indices[0]) if indices else 0
                out_isv.append((cg, res_pos, (*cp, node.origin)))
            return out_isv
        return []

