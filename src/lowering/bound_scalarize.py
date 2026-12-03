"""Element-wise scalarization of array and array-section assignments."""

from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from src.lowering.bound_stmt import BoundLoweringState

from src.abi.names import default_int_type_name
from src.cpp_ir.cpp_types import CppFundamentalType, CppNamedType, CppPointerType
from src.cpp_ir.expressions import (
    CppArrayRef,
    CppBinaryOp,
    CppExpression,
    CppFortranArrayRef,
    CppFunctionCall,
    CppLiteral,
    CppMethodCall,
    CppParenExpr,
    CppSliceRange,
    CppSliceRef,
    CppUnaryOp,
    CppVariableRef,
)
from src.cpp_ir.nodes import CppCompound, CppExprStmt, CppFor, CppStatement, CppVarDecl
from src.hir.bound_program import BoundProgram
from src.hir.guards import GuardArena
from src.hir.semantic_builder import source_field, source_scalar_bool, source_scalar_str, source_single_field
from src.hir.semantic_plans import ShapeForm, ShapeSpec
from src.hir.semantic_values import (
    EntityID,
    GuardID,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NodeID,
    ReferenceID,
)
from src.hir.source_model import SourceActual, SourceChild, SourceSyntaxClass
from src.intrinsics import runtime_name
from src.lowering.bound_expr import lower_bound_expr
from src.lowering.bound_guards import expr_rank_in_domain, expr_type_in_domain, guarded_case_value_or_none


def _single_resolved_entity(program: BoundProgram, nid: NodeID) -> EntityID | None:
    bnode = program.node(nid)
    if not isinstance(bnode.records, tuple):
        return None
    ref_id = next(
        (rec for rec in bnode.records if isinstance(rec, ReferenceID) and rec.field_path == ("name",)),
        None,
    )
    if ref_id is None:
        return None
    ref = program.reference(ref_id)
    if not ref.targets.cases:
        return None
    eids: set[EntityID] = set()
    for rc in ref.targets.cases:
        val = rc.value
        if not isinstance(val, EntityID):
            return None
        eids.add(val)
    if len(eids) != 1:
        return None
    return next(iter(eids))


def _is_scalarizable_intrinsic(t: object) -> bool:
    return isinstance(t, IntrinsicTypeExpr) and t.category in (
        IntrinsicCategory.INTEGER,
        IntrinsicCategory.REAL,
        IntrinsicCategory.COMPLEX,
        IntrinsicCategory.LOGICAL,
    )


def _is_safe_array_entity(
    program: BoundProgram,
    arena: GuardArena,
    domain: GuardID,
    eid: EntityID,
    *,
    is_whole_lhs: bool,
) -> bool:
    if not program.has_entity(eid):
        return False
    ent = program.entity(eid)
    if not ent.declarations:
        return False
    bdecl = ent.declarations[0]
    role = guarded_case_value_or_none(bdecl.role, domain, arena)
    if role is not None:
        if role.pointer or role.target:
            return False
        if is_whole_lhs and role.allocatable:
            return False
    cray_eids, _, equiv_eids = program.storage_kind_entity_sets()
    if eid in cray_eids or eid in equiv_eids:
        return False
    owner_syn = program.node(eid.scope.owner_node).syntax.source
    if owner_syn.syntax_class is SourceSyntaxClass.MODULE:
        if role is not None and role.allocatable:
            return True
        shp = guarded_case_value_or_none(bdecl.shape, domain, arena)
        if not isinstance(shp, ShapeSpec) or not shp.dimensions:
            return False
        for dim in shp.dimensions:
            lo_v = guarded_case_value_or_none(dim.lower_value, domain, arena)
            hi_v = guarded_case_value_or_none(dim.upper_value, domain, arena)
            if not isinstance(lo_v, int) or not isinstance(hi_v, int) or hi_v < lo_v:
                return False
    return True


def _is_contiguous_array_entity(
    program: BoundProgram,
    arena: GuardArena,
    domain: GuardID,
    eid: EntityID,
) -> bool:
    if not program.has_entity(eid):
        return False
    ent = program.entity(eid)
    if not ent.declarations:
        return False
    bdecl = ent.declarations[0]
    role = guarded_case_value_or_none(bdecl.role, domain, arena)
    owner_syn = program.node(eid.scope.owner_node).syntax.source
    if owner_syn.syntax_class is SourceSyntaxClass.MODULE and role is not None and role.allocatable:
        return False
    shp = guarded_case_value_or_none(bdecl.shape, domain, arena)
    if not isinstance(shp, ShapeSpec) or not shp.dimensions:
        return False
    form = guarded_case_value_or_none(shp.form, domain, arena)
    return form not in (ShapeForm.ASSUMED_SHAPE, ShapeForm.ASSUMED_RANK)


def _maybe_paren_lit(s: str) -> CppExpression:
    stripped = s.strip()
    if stripped.isidentifier() or stripped.lstrip("-").isdigit():
        return CppLiteral(value=s, lit_type="INTEGER")
    return CppParenExpr(inner=CppLiteral(value=s, lit_type="INTEGER"))


def _dim_bound_expr(
    program: BoundProgram,
    arena: GuardArena,
    domain: GuardID,
    eid: EntityID,
    base_expr: CppVariableRef,
    dim_idx: int,
    *,
    is_lower: bool,
    explicit_str: str | None,
    int_width: int,
    real_width: int,
) -> CppExpression:
    if explicit_str:
        return _maybe_paren_lit(explicit_str)
    ent = program.entity(eid)
    if ent.declarations:
        shp = guarded_case_value_or_none(ent.declarations[0].shape, domain, arena)
        if isinstance(shp, ShapeSpec) and dim_idx < len(shp.dimensions):
            dim = shp.dimensions[dim_idx]
            val = guarded_case_value_or_none(
                dim.lower_value if is_lower else dim.upper_value,
                domain,
                arena,
            )
            if isinstance(val, int):
                return CppLiteral(value=str(val), lit_type="INTEGER")
            if is_lower and not dim.lower_value.cases and dim.lower_expression is None:
                return CppLiteral(value="1", lit_type="INTEGER")
    fn = runtime_name("LBOUND" if is_lower else "UBOUND", int_width, real_width)
    return CppFunctionCall(
        name=fn,
        args=[base_expr, CppLiteral(value=str(dim_idx + 1), lit_type="INTEGER")],
        is_intrinsic=True,
    )


def try_lower_scalarized_array_assign(
    program: BoundProgram,
    arena: GuardArena,
    domain: GuardID,
    tgt_nid: NodeID,
    val_nid: NodeID,
    lhs_expr: CppExpression,
    int_width: int,
    real_width: int,
    active_state: BoundLoweringState,
) -> list[CppStatement] | None:
    """Lower an element-wise array/section assignment into a column-major loop nest."""
    lr = expr_rank_in_domain(program, tgt_nid)
    if lr < 1 or lr > 3:
        return None
    lt = expr_type_in_domain(program, tgt_nid)
    rt = expr_type_in_domain(program, val_nid)
    if not _is_scalarizable_intrinsic(lt) or not _is_scalarizable_intrinsic(rt):
        return None

    tgt_syn = program.node(tgt_nid).syntax.source
    tgt_sp = tgt_syn.node_id.structural_path
    tgt_tag = str(tgt_sp[1]) if len(tgt_sp) > 1 else ""
    if tgt_tag not in ("Identifier", "ArrayRef"):
        return None

    tgt_eid = _single_resolved_entity(program, tgt_nid)
    if tgt_eid is None:
        return None
    is_whole_lhs = tgt_tag == "Identifier"
    if not _is_safe_array_entity(program, arena, domain, tgt_eid, is_whole_lhs=is_whole_lhs):
        return None

    int_t = default_int_type_name(int_width)
    lhs_dims: list[tuple[CppExpression, CppExpression]] = []
    lhs_fixed_indices: list[str] = []

    if is_whole_lhs:
        if not isinstance(lhs_expr, CppVariableRef):
            return None
        lhs_base = lhs_expr
        for d in range(lr):
            lo_e = _dim_bound_expr(
                program, arena, domain, tgt_eid, lhs_base, d,
                is_lower=True, explicit_str=None, int_width=int_width, real_width=real_width,
            )
            hi_e = _dim_bound_expr(
                program, arena, domain, tgt_eid, lhs_base, d,
                is_lower=False, explicit_str=None, int_width=int_width, real_width=real_width,
            )
            lhs_dims.append((lo_e, hi_e))
        lhs_raw_indices: list[CppExpression] = [CppVariableRef(name=f"_lv{k}") for k in range(lr)]
    else:
        if not isinstance(lhs_expr, CppSliceRef) or lhs_expr.raw_array:
            return None
        slice_pos = [i for i, sr in enumerate(lhs_expr.slices) if sr.kind == "range"]
        if len(slice_pos) != lr:
            return None
        lhs_base = CppVariableRef(
            name=lhs_expr.name,
            safe_name=lhs_expr.safe_name,
            module_name=lhs_expr.module_name,
        )
        lhs_raw_indices = []
        k_idx = 0
        for d, sr in enumerate(lhs_expr.slices):
            if sr.kind == "index":
                lhs_raw_indices.append(_maybe_paren_lit(sr.lo))
                lhs_fixed_indices.append(sr.lo)
            elif sr.kind == "range":
                if sr.step is not None:
                    return None
                lo_e = _dim_bound_expr(
                    program, arena, domain, tgt_eid, lhs_base, d,
                    is_lower=True, explicit_str=sr.lo or None, int_width=int_width, real_width=real_width,
                )
                hi_e = _dim_bound_expr(
                    program, arena, domain, tgt_eid, lhs_base, d,
                    is_lower=False, explicit_str=sr.hi, int_width=int_width, real_width=real_width,
                )
                lhs_dims.append((lo_e, hi_e))
                lhs_raw_indices.append(CppVariableRef(name=f"_lv{k_idx}"))
                k_idx += 1
            else:
                return None

    hoisted_invs: list[tuple[str, CppExpression]] = []
    inv_cache: dict[str, str] = {}
    hoisted_offs: list[tuple[str, CppExpression]] = []
    off_cache: dict[str, str] = {}
    ptr_decls: list[CppVarDecl] = []
    ptr_cache: dict[str, str] = {}
    dim_cache: dict[str, str] = {}

    def _ptrdiff_var(expr: CppExpression, prefix: str) -> CppExpression:
        key = f"{prefix}:{expr.render()}"
        if key not in dim_cache:
            vname = f"{prefix}_{len(dim_cache)}"
            dim_cache[key] = vname
            ptr_decls.append(
                CppVarDecl(
                    name=vname,
                    type=CppNamedType(name="std::ptrdiff_t"),
                    init_expr=CppFunctionCall(name="static_cast<std::ptrdiff_t>", args=[expr], is_intrinsic=True),
                    is_const=True,
                )
            )
        return CppVariableRef(name=dim_cache[key])

    def _fast_array_ref(eid: EntityID, base: CppVariableRef, indices: list[CppExpression]) -> CppExpression:
        if not _is_contiguous_array_entity(program, arena, domain, eid):
            return CppFortranArrayRef(
                name=base.name,
                safe_name=base.safe_name,
                module_name=base.module_name,
                indices=indices,
            )
        bkey = base.render()
        if bkey not in ptr_cache:
            pname = f"_p_{len(ptr_cache)}"
            ptr_cache[bkey] = pname
            ptr_decls.append(
                CppVarDecl(
                    name=pname,
                    type=CppPointerType(pointee_type=CppFundamentalType("auto", 0)),
                    init_expr=CppMethodCall(target=base, method="data", args=[]),
                )
            )
        pname = ptr_cache[bkey]
        shp = guarded_case_value_or_none(program.entity(eid).declarations[0].shape, domain, arena)
        assert isinstance(shp, ShapeSpec)

        def _dim_lb(d: int) -> tuple[int | None, CppExpression]:
            dim = shp.dimensions[d]
            lv = guarded_case_value_or_none(dim.lower_value, domain, arena)
            if isinstance(lv, int):
                return lv, CppLiteral(value=str(lv), lit_type="INTEGER")
            if not dim.lower_value.cases and dim.lower_expression is None:
                return 1, CppLiteral(value="1", lit_type="INTEGER")
            lb_call = CppFunctionCall(
                name=runtime_name("LBOUND", int_width, real_width),
                args=[base, CppLiteral(value=str(d + 1), lit_type="INTEGER")],
                is_intrinsic=True,
            )
            return None, _ptrdiff_var(lb_call, "_f2c_lb")

        def _dim_ext(d: int) -> tuple[int | None, CppExpression]:
            dim = shp.dimensions[d]
            lv = guarded_case_value_or_none(dim.lower_value, domain, arena)
            uv = guarded_case_value_or_none(dim.upper_value, domain, arena)
            if not dim.lower_value.cases and dim.lower_expression is None:
                lv = 1
            if isinstance(lv, int) and isinstance(uv, int):
                ext_i = max(0, uv - lv + 1)
                return ext_i, CppLiteral(value=str(ext_i), lit_type="INTEGER")
            sz_call = CppFunctionCall(
                name=runtime_name("SIZE", int_width, real_width),
                args=[base, CppLiteral(value=str(d + 1), lit_type="INTEGER")],
                is_intrinsic=True,
            )
            return None, _ptrdiff_var(sz_call, "_f2c_ext")

        def _sub_lb(idx_e: CppExpression, lb_val: int | None, lb_e: CppExpression) -> CppExpression:
            if lb_val == 0:
                return idx_e
            if isinstance(idx_e, CppLiteral) and lb_val is not None and idx_e.value.lstrip("-").isdigit():
                return CppLiteral(value=str(int(idx_e.value) - lb_val), lit_type="INTEGER")
            return CppParenExpr(inner=CppBinaryOp(left=idx_e, op=" - ", right=lb_e))

        terms: list[CppExpression] = []
        stride_val: int | None = 1
        stride_expr: CppExpression = CppLiteral(value="1", lit_type="INTEGER")
        for d, idx_e in enumerate(indices):
            lb_val, lb_e = _dim_lb(d)
            off_e = _sub_lb(idx_e, lb_val, lb_e)
            if isinstance(off_e, CppLiteral) and off_e.value == "0":
                pass
            elif d == 0:
                terms.append(off_e)
            elif stride_val == 1:
                terms.append(off_e)
            else:
                mul_left = (
                    off_e
                    if isinstance(off_e, (CppLiteral, CppVariableRef, CppParenExpr))
                    else CppParenExpr(inner=off_e)
                )
                terms.append(CppBinaryOp(left=mul_left, op=" * ", right=stride_expr))
            if d + 1 < len(indices):
                ext_val, ext_e = _dim_ext(d)
                if stride_val is not None and ext_val is not None:
                    stride_val *= ext_val
                    stride_expr = CppLiteral(value=str(stride_val), lit_type="INTEGER")
                else:
                    stride_val = None
                    if isinstance(stride_expr, CppLiteral) and stride_expr.value == "1":
                        stride_expr = ext_e
                    else:
                        stride_expr = _ptrdiff_var(CppBinaryOp(left=stride_expr, op=" * ", right=ext_e), "_f2c_st")

        if not terms:
            flat_e: CppExpression = CppLiteral(value="0", lit_type="INTEGER")
        else:
            flat_e = terms[0]
            for t in terms[1:]:
                flat_e = CppBinaryOp(left=flat_e, op=" + ", right=t)
        return CppArrayRef(name=pname, indices=[flat_e], elem_form="FLAT")

    def _iter_child_node_ids(val: object) -> Iterator[NodeID]:
        if isinstance(val, SourceChild):
            yield val.node_id
            return
        if isinstance(val, SourceActual):
            yield from _iter_child_node_ids(val.value)
            return
        expr_nid = getattr(val, "expression_node", None)
        if isinstance(expr_nid, NodeID):
            yield expr_nid
        items = getattr(val, "items", None)
        if items is not None:
            for item in items:
                yield from _iter_child_node_ids(item)
        arms = getattr(val, "arms", None)
        if arms is not None:
            for arm in arms:
                arm_items = getattr(arm, "items", None)
                if arm_items is not None:
                    for item in arm_items:
                        yield from _iter_child_node_ids(item)

    def _contains_tgt_or_call(nid: NodeID) -> bool:
        syn = program.node(nid).syntax.source
        sp = syn.node_id.structural_path
        tag = str(sp[1]) if len(sp) > 1 else ""
        if tag in ("MemberAccess", "MemberArrayRef", "SubstringRef"):
            return True
        if tag == "FunctionCall":
            cp = program.call_plan_for_node(nid)
            if cp is not None:
                return True
        ref_e = _single_resolved_entity(program, nid)
        if ref_e == tgt_eid:
            return True
        for sf in syn.fields:
            for child_nid in _iter_child_node_ids(sf):
                if _contains_tgt_or_call(child_nid):
                    return True
        return False

    def _lower_scalar_with_hoist(nid: NodeID) -> CppExpression:
        syn = program.node(nid).syntax.source
        sp = syn.node_id.structural_path
        tag = str(sp[1]) if len(sp) > 1 else ""
        if tag == "BinaryOp":
            op = source_scalar_str(syn, "op").strip()
            if op in ("+", "-", "*", "/"):
                lf = source_single_field(syn, "left")
                rf = source_single_field(syn, "right")
                if isinstance(lf, SourceChild) and isinstance(rf, SourceChild):
                    res_b: CppExpression = CppBinaryOp(
                        left=_lower_scalar_with_hoist(lf.node_id),
                        op=f" {op} ",
                        right=_lower_scalar_with_hoist(rf.node_id),
                    )
                    if source_scalar_bool(syn, "parenthesized", False):
                        return CppParenExpr(inner=res_b)
                    return res_b
        if tag == "UnaryOp":
            op = source_scalar_str(syn, "op").strip()
            if op in ("+", "-"):
                opf = source_single_field(syn, "operand")
                if isinstance(opf, SourceChild):
                    res_u: CppExpression = CppUnaryOp(
                        op=op,
                        operand=_lower_scalar_with_hoist(opf.node_id),
                    )
                    if source_scalar_bool(syn, "parenthesized", False):
                        return CppParenExpr(inner=res_u)
                    return res_u
        expr = lower_bound_expr(
            program,
            nid,
            int_width,
            real_width,
            local_vars=active_state.local_vars or None,
            optional_bindings=active_state.optional_bindings,
            non_ptr_shadows=active_state.non_ptr_shadows,
        )
        if isinstance(expr, (CppFortranArrayRef, CppFunctionCall)):
            key = expr.render()
            if key not in inv_cache:
                iname = f"__inv{len(hoisted_invs)}"
                inv_cache[key] = iname
                hoisted_invs.append((iname, expr))
            return CppVariableRef(name=inv_cache[key])
        return expr

    def _hoist_offset(rhs_lo: CppExpression, lhs_lo: CppExpression, lv_idx: int) -> CppExpression:
        lhs_s = lhs_lo.render()
        rhs_s = rhs_lo.render()
        lv_ref = CppVariableRef(name=f"_lv{lv_idx}")
        if rhs_s == lhs_s:
            return lv_ref
        if (
            isinstance(rhs_lo, CppLiteral)
            and isinstance(lhs_lo, CppLiteral)
            and rhs_s.lstrip("-").isdigit()
            and lhs_s.lstrip("-").isdigit()
        ):
            delta = int(rhs_s) - int(lhs_s)
            if delta == 0:
                return lv_ref
            op_s = " + " if delta > 0 else " - "
            return CppBinaryOp(left=lv_ref, op=op_s, right=CppLiteral(value=str(abs(delta)), lit_type="INTEGER"))
        diff_e = CppBinaryOp(
            left=(
                rhs_lo
                if isinstance(rhs_lo, (CppLiteral, CppVariableRef, CppParenExpr))
                else CppParenExpr(inner=rhs_lo)
            ),
            op=" - ",
            right=(
                lhs_lo
                if isinstance(lhs_lo, (CppLiteral, CppVariableRef, CppParenExpr))
                else CppParenExpr(inner=lhs_lo)
            ),
        )
        key = diff_e.render()
        if key not in off_cache:
            oname = f"_f2c_off_{len(hoisted_offs)}"
            off_cache[key] = oname
            hoisted_offs.append((oname, diff_e))
        return CppBinaryOp(left=lv_ref, op=" + ", right=CppVariableRef(name=off_cache[key]))

    def _scalarize_rhs(nid: NodeID) -> CppExpression | None:
        r = expr_rank_in_domain(program, nid)
        syn = program.node(nid).syntax.source
        sp = syn.node_id.structural_path
        tag = str(sp[1]) if len(sp) > 1 else ""
        if r == 0:
            if _contains_tgt_or_call(nid):
                return None
            return _lower_scalar_with_hoist(nid)
        if r != lr:
            return None
        if tag == "BinaryOp":
            op = source_scalar_str(syn, "op").strip()
            if op not in ("+", "-", "*", "/"):
                return None
            lf = source_single_field(syn, "left")
            rf = source_single_field(syn, "right")
            if not isinstance(lf, SourceChild) or not isinstance(rf, SourceChild):
                return None
            le = _scalarize_rhs(lf.node_id)
            re_ = _scalarize_rhs(rf.node_id)
            if le is None or re_ is None:
                return None
            res: CppExpression = CppBinaryOp(left=le, op=f" {op} ", right=re_)
            if source_scalar_bool(syn, "parenthesized", False):
                return CppParenExpr(inner=res)
            return res
        if tag == "UnaryOp":
            op = source_scalar_str(syn, "op").strip()
            if op not in ("+", "-"):
                return None
            opf = source_single_field(syn, "operand")
            if not isinstance(opf, SourceChild):
                return None
            inner = _scalarize_rhs(opf.node_id)
            if inner is None:
                return None
            res_u: CppExpression = CppUnaryOp(op=op, operand=inner)
            if source_scalar_bool(syn, "parenthesized", False):
                return CppParenExpr(inner=res_u)
            return res_u
        if tag == "Identifier":
            ref_eid = _single_resolved_entity(program, nid)
            if ref_eid is None or not _is_safe_array_entity(program, arena, domain, ref_eid, is_whole_lhs=False):
                return None
            if ref_eid == tgt_eid and not is_whole_lhs:
                return None
            base_e = lower_bound_expr(
                program,
                nid,
                int_width,
                real_width,
                local_vars=active_state.local_vars or None,
                optional_bindings=active_state.optional_bindings,
                non_ptr_shadows=active_state.non_ptr_shadows,
            )
            if not isinstance(base_e, CppVariableRef):
                return None
            idxs: list[CppExpression] = []
            for d in range(lr):
                rhs_lo = _dim_bound_expr(
                    program, arena, domain, ref_eid, base_e, d,
                    is_lower=True, explicit_str=None, int_width=int_width, real_width=real_width,
                )
                idxs.append(_hoist_offset(rhs_lo, lhs_dims[d][0], d))
            return _fast_array_ref(ref_eid, base_e, idxs)
        if tag == "ArrayRef":
            ref_eid = _single_resolved_entity(program, nid)
            if ref_eid is None or not _is_safe_array_entity(program, arena, domain, ref_eid, is_whole_lhs=False):
                return None
            for sub_item in source_field(syn, "subscripts"):
                for child_nid in _iter_child_node_ids(sub_item):
                    if _contains_tgt_or_call(child_nid):
                        return None
            arr_e = lower_bound_expr(
                program,
                nid,
                int_width,
                real_width,
                local_vars=active_state.local_vars or None,
                optional_bindings=active_state.optional_bindings,
                non_ptr_shadows=active_state.non_ptr_shadows,
            )
            if not isinstance(arr_e, CppSliceRef) or arr_e.raw_array:
                return None
            rhs_ranges = [sr for sr in arr_e.slices if sr.kind == "range"]
            if len(rhs_ranges) != lr:
                return None
            rhs_base = CppVariableRef(
                name=arr_e.name,
                safe_name=arr_e.safe_name,
                module_name=arr_e.module_name,
            )
            rhs_dims: list[tuple[CppExpression, CppExpression]] = []
            rhs_fixed: list[str] = []
            new_indices: list[CppExpression] = []
            k_rhs = 0
            for d, sr in enumerate(arr_e.slices):
                if sr.kind == "index":
                    new_indices.append(_maybe_paren_lit(sr.lo))
                    rhs_fixed.append(sr.lo)
                elif sr.kind == "range":
                    if sr.step is not None:
                        return None
                    r_lo = _dim_bound_expr(
                        program, arena, domain, ref_eid, rhs_base, d,
                        is_lower=True, explicit_str=sr.lo or None, int_width=int_width, real_width=real_width,
                    )
                    r_hi = _dim_bound_expr(
                        program, arena, domain, ref_eid, rhs_base, d,
                        is_lower=False, explicit_str=sr.hi, int_width=int_width, real_width=real_width,
                    )
                    rhs_dims.append((r_lo, r_hi))
                    new_indices.append(_hoist_offset(r_lo, lhs_dims[k_rhs][0], k_rhs))
                    k_rhs += 1
                else:
                    return None
            if ref_eid == tgt_eid:
                if is_whole_lhs:
                    return None
                if rhs_fixed != lhs_fixed_indices:
                    return None
                for (r_lo, r_hi), (l_lo, l_hi) in zip(rhs_dims, lhs_dims):
                    if r_lo.render() != l_lo.render() or r_hi.render() != l_hi.render():
                        return None
            return _fast_array_ref(ref_eid, rhs_base, new_indices)
        return None

    lhs_elem = _fast_array_ref(tgt_eid, lhs_base, lhs_raw_indices)
    rhs_elem = _scalarize_rhs(val_nid)
    if rhs_elem is None:
        return None

    block_stmts: list[CppStatement] = []
    bound_names: list[tuple[str, str]] = []
    for k, (lo_e, hi_e) in enumerate(lhs_dims):
        if isinstance(lo_e, CppLiteral):
            lo_s = lo_e.render()
        else:
            lo_n = f"_f2c_lo_{k}"
            block_stmts.append(CppVarDecl(name=lo_n, type=CppFundamentalType(int_t, int_width), init_expr=lo_e, is_const=True))
            lo_s = lo_n
        if isinstance(hi_e, CppLiteral):
            hi_s = hi_e.render()
        else:
            hi_n = f"_f2c_hi_{k}"
            block_stmts.append(CppVarDecl(name=hi_n, type=CppFundamentalType(int_t, int_width), init_expr=hi_e, is_const=True))
            hi_s = hi_n
        bound_names.append((lo_s, hi_s))

    block_stmts.extend(ptr_decls)
    for oname, off_e in hoisted_offs:
        block_stmts.append(CppVarDecl(name=oname, type=CppFundamentalType(int_t, int_width), init_expr=off_e, is_const=True))
    for iname, inv_e in hoisted_invs:
        block_stmts.append(CppVarDecl(name=iname, type=CppFundamentalType("auto", 0), init_expr=inv_e, is_const=True))

    body: list[CppStatement] = [
        CppExprStmt(expr_obj=CppBinaryOp(left=lhs_elem, op=" = ", right=rhs_elem))
    ]
    for k in range(lr):
        lo_s, hi_s = bound_names[k]
        lv_name = f"_lv{k}"
        loop = CppFor(
            init=f"{int_t} {lv_name} = {lo_s}",
            cond_obj=CppBinaryOp(
                left=CppVariableRef(name=lv_name),
                op=" <= ",
                right=CppVariableRef(name=hi_s),
            ),
            incr=f"++{lv_name}",
            body=body,
        )
        body = [loop]

    block_stmts.extend(body)
    return [CppCompound(stmts=block_stmts)]
