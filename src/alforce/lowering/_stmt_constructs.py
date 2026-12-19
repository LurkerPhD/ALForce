"""Control-flow, DO, SELECT CASE, WHERE, FORALL, and ASSOCIATE construct lowering."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import fields, is_dataclass
import re

from alforce.abi.names import (
    default_int_type_name,
    do_add_fn_name,
    do_trip_fn_name,
)
from alforce.abi.target import DEFAULT_TARGET
from alforce.cpp_ir.analysis import body_defines_label, body_has_goto_to
from alforce.cpp_ir.cpp_types import (
    CppFundamentalType,
    CppNamedType,
    CppReferenceType,
    CppType,
)
from alforce.cpp_ir.expressions import (
    CppArrayRef,
    CppBinaryOp,
    CppExpression,
    CppF2CAbiCall,
    CppF2CArg,
    CppFortranArrayRef,
    CppFunctionCall,
    CppIndirectCall,
    CppLiteral,
    CppMemberAccess,
    CppMethodCall,
    CppParenExpr,
    CppSliceRef,
    CppStringLiteral,
    CppStaticCast,
    CppSubstringRef,
    CppUnaryOp,
    CppVariableRef,
)
from alforce.cpp_ir.nodes import (
    CppBreak,
    CppCase,
    CppCloseStmt,
    CppCompound,
    CppElsewhere,
    CppExprStmt,
    CppFor,
    CppForallIndex,
    CppIf,
    CppForallStmt,
    CppInquireStmt,
    CppIolengthStmt,
    CppLabel,
    CppOpenStmt,
    CppReadStmt,
    CppStatement,
    CppSwitch,
    CppVarDecl,
    CppWhereStmt,
    CppWhile,
)
from alforce.hir.bound_program import BoundProgram, MissingBoundRecord
from alforce.hir.semantic_values import EntityKind
from alforce.lowering.bound_guards import (
    expr_const_in_domain,
    expr_rank_in_domain,
    expr_type_in_domain,
    guarded_case_value,
    guarded_case_value_or_none,
    guarded_comp_type_or_none,
    uniform_guarded_value,
    uniform_guarded_value_or_none,
)
from alforce.hir.guards import GuardArena, Proof
from alforce.hir.semantic_builder import (
    source_array_subscripts,
    source_field,
    source_scalar_bool,
    source_scalar_int,
    source_scalar_str,
    source_single_field,
)
from alforce.hir.semantic_plans import (
    ShapeForm,
    ShapeSpec,
)
from alforce.hir.semantic_values import (
    DerivedTypeExpr,
    EntityID,
    GuardID,
    IntentMode,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NodeID,
    ReferenceID,
    ScopeID,
    ScopeKind,
    StorageKind,
    TypeID,
    UnlimitedPolymorphicTypeExpr,
)
from alforce.hir.source_model import (
    SourceChild,
    SourceScalarValue,
    SourceChoice,
    SourceFieldValueChoice,
    SourceMappingValue,
    SourceNode,
    SourceSequenceValue,
)
from alforce.intrinsics import METADATA_INQUIRY_INTRINSICS, runtime_name
from alforce.lowering.bound_array import (
    type_expr_to_cpp,
    type_expr_to_cpp as _type_expr_to_cpp,
)
from alforce.lowering.bound_expr import (
    lower_bound_expr,
    lower_bound_field_expr,
    operand_field_arms,
)

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from alforce.lowering.bound_stmt import BoundLoweringState


def _lower_body_fields(
    program: BoundProgram,
    arena: GuardArena,
    items: tuple[object, ...],
    int_width: int,
    real_width: int,
    emitted_entities: set[EntityID],
    state: BoundLoweringState,
) -> list[CppStatement]:
    from alforce.lowering.bound_stmt import lower_bound_body_item

    out: list[CppStatement] = []
    for item in items:
        lower_bound_body_item(
            program,
            arena,
            item,
            int_width,
            real_width,
            emitted_entities,
            out,
            state=state,
        )
    from alforce.lowering.bound_omp import (
        omp_abi_companions,
        omp_constant_names_for_scope,
        reattach_pending_omp_directives,
    )
    return reattach_pending_omp_directives(
        out,
        constant_names=omp_constant_names_for_scope(program, state.scope_id),
        abi_companions=omp_abi_companions(program, state.optional_bindings),
    )




def _step_sign_class(step_s: str | None) -> str:
    if step_s is None:
        return "pos"
    s = str(step_s).strip()
    while len(s) >= 2 and s.startswith("(") and s.endswith(")"):
        s = s[1:-1].strip()
    if not s:
        return "runtime"
    compact = re.sub(r"\s+", "", s)
    if re.match(r"^[+-]?\d+(\.\d+)?([eE][+-]?\d+)?$", compact):
        return "neg" if compact.startswith("-") else "pos"
    if compact.startswith("-(") and compact.endswith(")"):
        inner = compact[2:-1]
        if re.match(r"^[+-]?\d+(\.\d+)?([eE][+-]?\d+)?$", inner):
            return "neg"
    return "runtime"


def _toks_unit_step(st_toks: Sequence[str] | None) -> int | None:
    if not st_toks:
        return 1
    toks = [t.strip() for t in st_toks if t and t.strip()]
    if toks == ["1"]:
        return 1
    if toks == ["-1"] or toks == ["-", "1"]:
        return -1
    return None


def _is_compile_time_constant_str(rendered: str | None) -> bool:
    if rendered is None:
        return False
    s = str(rendered).strip()
    while len(s) >= 2 and s.startswith("(") and s.endswith(")"):
        s = s[1:-1].strip()
    compact = re.sub(r"\s+", "", s)
    return bool(re.match(r"^[+-]?\d+(\.\d+)?([eE][+-]?\d+)?$", compact))


def _literal_int_value(rendered: str | None) -> int | None:
    if rendered is None:
        return None
    s = str(rendered).strip()
    changed = True
    while changed:
        changed = False
        while len(s) >= 2 and s.startswith("(") and s.endswith(")"):
            s = s[1:-1].strip()
            changed = True
        m_cast = re.match(r"^(?:f2c_i[1248]|static_cast<[^>]+>)\((.+)\)$", s)
        if m_cast:
            s = m_cast.group(1).strip()
            changed = True
    compact = re.sub(r"\s+", "", s)
    compact = re.sub(r"(?:ULL|ull|LL|ll|UL|ul|LU|lu|[ULul])$", "", compact)
    return int(compact) if re.match(r"^[+-]?\d+$", compact) else None


def _do_end_can_reach_model(end_s: str | None, step_s: str | None, int_width: int) -> bool:
    cls = _step_sign_class(step_s)
    if cls == "runtime":
        return False
    if end_s and ("numeric_limits" in end_s or "::max()" in end_s or "::min()" in end_s):
        return True
    mag = _literal_int_value(step_s)
    if mag is None:
        mag = 1
    mag = abs(mag) or 1
    tmax = 2 ** (8 * int_width - 1) - 1
    tmin = -tmax - 1
    value = _literal_int_value(end_s)
    if value is not None:
        return (value > tmax - mag) if cls == "pos" else (value < tmin + mag)
    return False


def _wrap_construct_name_for(stmts: list[CppStatement], cname: str) -> list[CppStatement]:
    if not cname:
        return stmts
    for s in stmts:
        if isinstance(s, CppFor):
            s.body.append(CppLabel(name=f"f2c_continue_{cname}"))
    scope_body = [
        *stmts,
        CppLabel(name=f"f2c_exit_{cname}"),
        CppExprStmt(expr_obj=CppLiteral(value="")),
    ]
    return [CppCompound(stmts=scope_body)]


def _wrap_construct_name_while(stmts: list[CppStatement], cname: str) -> list[CppStatement]:
    if not cname:
        return stmts
    return [
        CppLabel(name=f"f2c_continue_{cname}"),
        *stmts,
        CppLabel(name=f"f2c_exit_{cname}"),
        CppExprStmt(expr_obj=CppLiteral(value="")),
    ]


def _lower_if_block(
    program: BoundProgram,
    arena: GuardArena,
    syntax: SourceNode,
    int_width: int,
    real_width: int,
    emitted_entities: set[EntityID],
    state: BoundLoweringState,
) -> list[CppStatement]:
    domain_g = program.node(syntax.node_id).source_guard
    cond_fld = source_single_field(syntax, "condition")
    cond = lower_bound_field_expr(
        program, arena, cond_fld, domain_g, int_width, real_width,
        local_vars=state.local_vars or None, optional_bindings=state.optional_bindings,
        non_ptr_shadows=state.non_ptr_shadows,
    )
    then_body = _lower_body_fields(
        program, arena, source_field(syntax, "then_body"), int_width, real_width, emitted_entities, state
    )
    else_body = _lower_body_fields(
        program, arena, source_field(syntax, "else_body"), int_width, real_width, emitted_entities, state
    )

    for eif_item in reversed(source_field(syntax, "else_if_blocks")):
        if not isinstance(eif_item, SourceChild):
            continue
        eif_syntax = program.node(eif_item.node_id).syntax.source
        eif_cond_fld = source_single_field(eif_syntax, "condition")
        eif_g = program.node(eif_item.node_id).source_guard
        eif_cond = lower_bound_field_expr(
            program, arena, eif_cond_fld, eif_g, int_width, real_width,
            local_vars=state.local_vars or None, optional_bindings=state.optional_bindings,
            non_ptr_shadows=state.non_ptr_shadows,
        )
        eif_body = _lower_body_fields(
            program, arena, source_field(eif_syntax, "then_body"), int_width, real_width, emitted_entities, state
        )
        else_body = [CppIf(cond_obj=eif_cond, then_body=eif_body, else_body=else_body)]

    result: list[CppStatement] = [
        CppIf(cond_obj=cond, then_body=then_body, else_body=else_body)
    ]
    endif_label = source_scalar_int(syntax, "endif_label", 0)
    if endif_label > 0:
        result.append(CppLabel(label=endif_label))
    return result


def _collect_lhs_subscript_names(program: BoundProgram, nid: NodeID, out: set[str]) -> None:
    """Collect variable/array names referenced inside LHS subscript/member indices."""
    syn = program.node(nid).syntax.source
    sp = syn.node_id.structural_path
    tag = str(sp[1]) if len(sp) > 1 else ""
    if tag == "ArrayRef":
        arr_parts = source_array_subscripts(syn)
        if arr_parts is not None:
            for sub in arr_parts[1]:
                for child_s in (sub.expr_node, sub.lower_node, sub.upper_node, sub.step_node):
                    if child_s is not None:
                        _collect_expr_ident_names(program, child_s, out)
        return
    if tag in ("MemberAccess", "MemberArrayRef"):
        tgt_m = source_single_field(syn, "target")
        if isinstance(tgt_m, SourceChild):
            _collect_lhs_subscript_names(program, tgt_m.node_id, out)
        arr_parts_m = source_array_subscripts(syn)
        if arr_parts_m is not None:
            for sub in arr_parts_m[1]:
                for child_s in (sub.expr_node, sub.lower_node, sub.upper_node, sub.step_node):
                    if child_s is not None:
                        _collect_expr_ident_names(program, child_s, out)


def _swap_forall_outer_lhs_name(expr: CppExpression, snap_to_lhs: Mapping[str, str]) -> CppExpression:
    """Restore outer target container name from snapshot temp back to live LHS array."""
    from dataclasses import replace as _dc_replace_lhs
    if isinstance(expr, CppArrayRef):
        if expr.name in snap_to_lhs:
            return _dc_replace_lhs(expr, name=snap_to_lhs[expr.name])
    elif isinstance(expr, (CppFortranArrayRef, CppVariableRef, CppSubstringRef, CppSliceRef)):
        snap_key = expr.safe_name or expr.name
        if snap_key in snap_to_lhs:
            orig_n = snap_to_lhs[snap_key]
            return _dc_replace_lhs(expr, name=orig_n, safe_name=orig_n)
    if isinstance(expr, CppMemberAccess) and expr.target is not None:
        return _dc_replace_lhs(expr, target=_swap_forall_outer_lhs_name(expr.target, snap_to_lhs))
    if isinstance(expr, CppMethodCall) and expr.target is not None:
        return _dc_replace_lhs(expr, target=_swap_forall_outer_lhs_name(expr.target, snap_to_lhs))
    return expr


def _parse_toks_to_cpp(
    toks: Sequence[str],
    program: BoundProgram,
    scope_id: ScopeID | None,
    state: BoundLoweringState,
    int_width: int,
    real_width: int,
    *,
    where_loop_var: str | None = None,
    where_size_owner: list[CppExpression] | None = None,
) -> CppExpression:
    """Parse a recovered Fortran token slice (from ConstructTokenHeader) into a CppExpression."""
    from alforce.intrinsics import FORTRAN_INTRINSIC_TO_C, runtime_name
    from alforce.type_mapping import literal_to_cpp

    clean_toks = [t for t in toks if t and not t.isspace()]
    pos = [0]

    # Build quick entity lookup for scope_id + parent scopes + visible entities
    scope_entities: dict[str, tuple[EntityID, str, str, int]] = {}
    if scope_id is not None:
        walk_s: ScopeID | None = scope_id
        ordered_scopes: list[ScopeID] = []
        while walk_s is not None:
            ordered_scopes.append(walk_s)
            walk_s = walk_s.parent
        scope_depth = {s: i for i, s in enumerate(ordered_scopes)}
        best_depth: dict[str, int] = {}
        for ent in program.entities:
            eid = ent.entity_id
            d_s = scope_depth.get(eid.scope, 999)
            try:
                np = program.single_name_for(eid)
            except (MissingBoundRecord, ValueError):
                continue
            try:
                v_key = source_scalar_str(program.node(eid.declaration_node).syntax.source, "name").strip().lower() if eid.declaration_node is not None else np.emitted_name.lower()
            except MissingBoundRecord:
                v_key = np.emitted_name.lower()
            v_key = v_key or np.emitted_name.lower()
            rk = 0
            if ent.declarations and ent.declarations[0].shape.cases:
                sh = uniform_guarded_value_or_none(ent.declarations[0].shape)
                if isinstance(sh, ShapeSpec):
                    rk = len(sh.dimensions)
            prev_d = best_depth.get(v_key, 1000)
            if d_s < prev_d:
                best_depth[v_key] = d_s
                scope_entities[v_key] = (eid, np.emitted_name, np.module_name, rk)

    def _peek() -> str | None:
        return clean_toks[pos[0]] if pos[0] < len(clean_toks) else None

    def _peek_low() -> str | None:
        t = _peek()
        return t.lower() if t is not None else None

    def _consume() -> str:
        t = clean_toks[pos[0]]
        pos[0] += 1
        return t

    # Handle dotted operators split across tokens: ['.', 'and', '.'] -> '.and.'
    merged_toks: list[str] = []
    mi = 0
    while mi < len(clean_toks):
        if (
            clean_toks[mi] == "."
            and mi + 2 < len(clean_toks)
            and clean_toks[mi + 1].isalpha()
            and clean_toks[mi + 2] == "."
        ):
            merged_toks.append("." + clean_toks[mi + 1].lower() + ".")
            mi += 3
        elif (
            clean_toks[mi] in ("/", "=", "<", ">", "*")
            and mi + 1 < len(clean_toks)
            and clean_toks[mi] + clean_toks[mi + 1] in ("/=", "==", "<=", ">=", "**")
        ):
            merged_toks.append(clean_toks[mi] + clean_toks[mi + 1])
            mi += 2
        else:
            merged_toks.append(clean_toks[mi])
            mi += 1
    clean_toks = merged_toks

    def _parse_expr(min_prec: int = 0) -> CppExpression:
        lhs = _parse_unary()
        op_table: dict[str, tuple[int, str, bool]] = {
            ".eqv.": (1, " == ", False),
            ".neqv.": (1, " != ", False),
            ".or.": (2, " || ", False),
            ".and.": (3, " && ", False),
            "==": (4, " == ", False),
            ".eq.": (4, " == ", False),
            "/=": (4, " != ", False),
            ".ne.": (4, " != ", False),
            "<": (4, " < ", False),
            ".lt.": (4, " < ", False),
            "<=": (4, " <= ", False),
            ".le.": (4, " <= ", False),
            ">": (4, " > ", False),
            ".gt.": (4, " > ", False),
            ">=": (4, " >= ", False),
            ".ge.": (4, " >= ", False),
            "+": (5, " + ", False),
            "-": (5, " - ", False),
            "*": (6, " * ", False),
            "/": (6, " / ", False),
            "**": (7, "**", True),
        }
        while True:
            olow = _peek_low()
            if olow is None or olow not in op_table:
                break
            prec, cpp_op, right_assoc = op_table[olow]
            if prec < min_prec:
                break
            _consume()
            rhs = _parse_expr(prec if right_assoc else prec + 1)
            if cpp_op == "**":
                lhs = CppFunctionCall(name=runtime_name("POW", int_width, real_width), args=[lhs, rhs], is_intrinsic=True)
            else:
                lhs = CppBinaryOp(left=lhs, op=cpp_op, right=rhs)
        return lhs

    def _parse_unary() -> CppExpression:
        olow = _peek_low()
        if olow == "-":
            _consume()
            return CppUnaryOp(op="-", operand=_parse_unary())
        if olow == "+":
            _consume()
            return _parse_unary()
        if olow == ".not.":
            _consume()
            return CppUnaryOp(op="!", operand=_parse_unary())
        return _parse_primary()

    def _parse_primary() -> CppExpression:
        t = _peek()
        if t is None:
            return CppLiteral(value="0", lit_type="INTEGER")
        if t == "(":
            _consume()
            inner = _parse_expr(0)
            if _peek() == ")":
                _consume()
            return CppParenExpr(inner=inner)
        _consume()
        tl = t.lower()
        if tl in (".true.", ".false."):
            return CppLiteral(value="true" if tl == ".true." else "false", lit_type="LOGICAL")
        if (t.startswith("'") and t.endswith("'")) or (t.startswith('"') and t.endswith('"')):
            cv = literal_to_cpp("CHARACTER", t) or '""'
            return CppStringLiteral(value=cv)
        if t[0].isdigit() or t[0] == ".":
            lit_cpp = literal_to_cpp("DOUBLE" if "d" in tl else ("REAL" if ("." in t or "e" in tl) else "INTEGER"), t.replace("d", "e").replace("D", "E"))
            return CppLiteral(value=lit_cpp or t, lit_type="REAL" if ("." in t or "e" in tl or "d" in tl) else "INTEGER")
        ident_l = tl
        if _peek() == "(":
            _consume()
            args_e: list[CppExpression] = []
            if _peek() != ")":
                while True:
                    args_e.append(_parse_expr(0))
                    if _peek() == ",":
                        _consume()
                    else:
                        break
            if _peek() == ")":
                _consume()
            if ident_l in state.local_vars:
                vname_m = state.local_vars[ident_l]
                return CppFortranArrayRef(name=vname_m, safe_name=vname_m, indices=args_e)
            ent_info = scope_entities.get(ident_l)
            if ent_info is not None and ent_info[3] > 0:
                _, en_m, mod_m, _ = ent_info
                return CppFortranArrayRef(name=en_m, safe_name=en_m, module_name=mod_m, indices=args_e)
            intr_up = ident_l.upper()
            if intr_up in FORTRAN_INTRINSIC_TO_C or intr_up in ("REAL", "INT", "ABS", "MOD", "MIN", "MAX"):
                return CppFunctionCall(name=runtime_name(intr_up, int_width, real_width), args=args_e, is_intrinsic=True)
            return CppFunctionCall(name=ident_l, args=args_e)
        if ident_l in state.local_vars:
            vref: CppExpression = CppVariableRef(name=state.local_vars[ident_l])
            rk_v = 0
        elif ident_l in scope_entities:
            _, en_v, mod_v, rk_v = scope_entities[ident_l]
            vref = CppVariableRef(name=en_v, module_name=mod_v)
        else:
            vref = CppVariableRef(name=ident_l)
            rk_v = 0
        if where_loop_var is not None and rk_v > 0:
            if where_size_owner is not None and not where_size_owner:
                where_size_owner.append(vref)
            return CppMethodCall(
                target=vref,
                method="flat_elem",
                args=[CppBinaryOp(left=CppVariableRef(name=where_loop_var), op=" - ", right=CppLiteral(value="1", lit_type="INTEGER"))],
            )
        return vref

    return _parse_expr(0)


def _cpp_node_refs_var(node: object, var_name: str) -> bool:
    """Return True if *node* references variable *var_name*."""
    stack: list[object] = [node]
    while stack:
        cur = stack.pop()
        if cur is None or isinstance(cur, (str, int, float, bool, bytes)):
            continue
        if isinstance(cur, CppVariableRef):
            if cur.name == var_name:
                return True
            continue
        if isinstance(cur, CppLiteral):
            if re.search(rf"\b{re.escape(var_name)}\b", cur.value):
                return True
            continue
        if isinstance(cur, (tuple, list)):
            stack.extend(cur)
        elif is_dataclass(cur):
            for f in fields(cur):
                stack.append(getattr(cur, f.name))
    return False


def _cpp_expr_or_stmts_may_modify(stmts: Sequence[CppStatement], var_name: str) -> bool:
    """Conservatively return True if any lowered statement/expression in *stmts* may modify *var_name*."""
    var_pat = re.compile(rf"\b{re.escape(var_name)}\b")
    stack: list[object] = list(stmts)
    while stack:
        cur = stack.pop()
        if cur is None or isinstance(cur, (str, int, float, bool, bytes)):
            continue
        if isinstance(cur, (CppReadStmt, CppInquireStmt, CppOpenStmt, CppCloseStmt, CppIolengthStmt)):
            return True
        if isinstance(cur, CppFor):
            if (cur.init and var_pat.search(cur.init)) or (cur.incr and var_pat.search(cur.incr)):
                return True
        elif isinstance(cur, CppBinaryOp):
            if cur.op.strip() in ("=", "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "<<=", ">>="):
                if _cpp_node_refs_var(cur.left, var_name):
                    return True
        elif isinstance(cur, CppUnaryOp):
            if cur.op.strip() in ("++", "--", "&"):
                if _cpp_node_refs_var(cur.operand, var_name):
                    return True
        elif isinstance(cur, (CppF2CArg, CppF2CAbiCall, CppIndirectCall)):
            if _cpp_node_refs_var(cur, var_name):
                return True
        elif isinstance(cur, CppFunctionCall) and not cur.is_intrinsic:
            if _cpp_node_refs_var(cur.args, var_name):
                return True
        elif isinstance(cur, CppLiteral):
            if var_pat.search(cur.value):
                return True
        if isinstance(cur, (tuple, list)):
            stack.extend(cur)
        elif is_dataclass(cur):
            for f in fields(cur):
                stack.append(getattr(cur, f.name))
    return False


def _member_access_root_var(expr: CppExpression) -> CppVariableRef | None:
    """Return the root variable of a pure scalar member-access chain, else None.

    Only a bare variable or a chain of scalar ``CppMemberAccess`` steps on it
    is pure: subscripts and through-pointer dereferences evaluate arbitrary
    expressions or read mutable pointee data, so both are rejected.
    """
    cur: CppExpression | None = expr
    while isinstance(cur, CppMemberAccess):
        if cur.via_pointer or cur.indices or not cur.member:
            return None
        cur = cur.target
    return cur if isinstance(cur, CppVariableRef) else None


def _member_chain_components_readonly(
    program: BoundProgram,
    arena: GuardArena,
    node_id: NodeID,
) -> bool:
    """Return True if every component in a MemberAccess chain is non-pointer data."""
    from alforce.lowering._stmt_alloc_ptr import _member_component_entity

    cur_id: NodeID | None = node_id
    while cur_id is not None:
        bn = program.node(cur_id)
        syn = bn.syntax.source
        sp = syn.node_id.structural_path
        tag = str(sp[1]) if isinstance(sp, tuple) and len(sp) > 1 else ""
        if tag == "Identifier":
            return True
        if tag != "MemberAccess":
            return False
        comp_eid = _member_component_entity(program, syn, bn.source_guard)
        if comp_eid is None or not program.has_entity(comp_eid):
            return False
        decls = program.entity(comp_eid).declarations
        if len(decls) != 1:
            return False
        role = guarded_case_value_or_none(decls[0].role, bn.source_guard, arena)
        if role is None:
            return False
        # A pointer component's value is read through its association, so
        # another alias may define the pointee without defining the parent.
        # A TARGET component can be pointer-associated the same way, and an
        # allocatable/volatile component has storage outside the parent's
        # invariant data.
        if role.pointer or role.target or role.allocatable or role.volatile:
            return False
        tgt_f = source_single_field(syn, "target")
        if not isinstance(tgt_f, SourceChild):
            return False
        cur_id = tgt_f.node_id
    return False


def _entity_is_loop_invariant(
    program: BoundProgram,
    arena: GuardArena,
    target_eid: EntityID,
    body: Sequence[CppStatement],
    root_cpp: str,
) -> bool:
    """Return True if the entity *target_eid* cannot be redefined across *body*."""
    if not program.has_entity(target_eid):
        return False
    decls = program.entity(target_eid).declarations
    if len(decls) != 1:
        return False
    role = guarded_case_value_or_none(decls[0].role, arena.true(), arena)
    if role is None:
        return False
    if role.parameter:
        return True
    if role.pointer or role.target or role.allocatable or role.volatile:
        return False
    if role.dummy:
        return role.intent is IntentMode.IN and not role.optional
    if role.entity_kind is not EntityKind.DATA or target_eid.scope.kind is not ScopeKind.PROCEDURE:
        return False
    if role.save:
        return False
    for sp in program.storage_for_scope(target_eid.scope):
        if not any(m.entity == target_eid for m in sp.members):
            continue
        # A single-member LOCAL plan is unaliased storage owned by this entity;
        # shared plans (COMMON/EQUIVALENCE/CRAY_POINTEE/ENTRY_SHARED) or
        # multi-member plans allow modification through another name.
        if sp.storage_id.kind is not StorageKind.LOCAL or len(sp.members) != 1:
            return False
    return not _cpp_expr_or_stmts_may_modify(body, root_cpp)


def _identifier_root_designator(
    program: BoundProgram,
    node_id: NodeID,
) -> tuple[EntityID, str] | None:
    """Resolve a bare Identifier node to its target entity and emitted C++ name."""
    bnode = program.node(node_id)
    syn = bnode.syntax.source
    sp = syn.node_id.structural_path
    tag = str(sp[1]) if isinstance(sp, tuple) and len(sp) > 1 else ""
    if tag != "Identifier":
        return None
    if not isinstance(bnode.records, tuple):
        return None
    ref_id = next((rec for rec in bnode.records if isinstance(rec, ReferenceID)), None)
    if ref_id is None:
        return None
    bref = program.reference(ref_id)
    if len(bref.targets.cases) != 1:
        return None
    eid = uniform_guarded_value(bref.targets)
    if not program.has_entity(eid):
        return None
    return eid, program.single_name_for(eid).emitted_name


def _is_metadata_inquiry_end(
    program: BoundProgram,
    arena: GuardArena,
    end_fld: object,
    end_expr: CppExpression,
    body: Sequence[CppStatement],
) -> bool:
    """Return True if *end_expr* is a metadata inquiry over invariant designators.

    An inquiry like ``SIZE(a)`` answers a property of ``a``'s descriptor
    (F2018 15.5.2.3) rather than reading element values, so it is loop
    invariant whenever every non-constant actual designator cannot be
    redefined across *body*.  Keeping the call in the loop bound avoids
    hoisting it into a synthetic ``_do_end_<n>`` prelude outside an enclosing
    OpenMP region; the Fortran variables the inquiry names are the ones the
    source's ``shared``/``private`` clauses already cover.
    """
    if not isinstance(end_expr, CppFunctionCall) or not isinstance(end_fld, SourceChild):
        return False
    plan = program.intrinsic_plan_for_node(end_fld.node_id)
    if plan is None:
        return False
    g = program.node(end_fld.node_id).source_guard
    variant = guarded_case_value_or_none(plan.variant, g, arena)
    if variant is None or variant.intrinsic_name.upper() not in METADATA_INQUIRY_INTRINSICS:
        return False
    if not variant.actuals:
        return False
    for actual in variant.actuals:
        if expr_const_in_domain(program, actual.node_id, g, arena) is not None:
            continue
        root = _identifier_root_designator(program, actual.node_id)
        if root is None:
            return False
        if not _entity_is_loop_invariant(program, arena, root[0], body, root[1]):
            return False
    return True


def _is_loop_invariant_end(
    program: BoundProgram,
    arena: GuardArena,
    end_fld: object,
    end_expr: CppExpression,
    body: Sequence[CppStatement],
    var_cpp: str,
) -> bool:
    """Return True if *end_expr* is a scalar lvalue guaranteed invariant across *body*."""
    if _is_metadata_inquiry_end(program, arena, end_fld, end_expr, body):
        return True
    root_ref = _member_access_root_var(end_expr)
    if root_ref is None or root_ref.name == var_cpp:
        return False
    if not isinstance(end_fld, SourceChild):
        return False
    if isinstance(end_expr, CppMemberAccess) and not _member_chain_components_readonly(
        program, arena, end_fld.node_id
    ):
        return False
    bnode = program.node(end_fld.node_id)
    if not isinstance(bnode.records, tuple):
        return False
    ref_id = next((rec for rec in bnode.records if isinstance(rec, ReferenceID)), None)
    if ref_id is None:
        return False
    bref = program.reference(ref_id)
    if len(bref.targets.cases) != 1:
        return False
    target_eid = uniform_guarded_value(bref.targets)
    if not _entity_is_loop_invariant(program, arena, target_eid, body, root_ref.name):
        return False
    # A bound naming the loop's own control variable changes every iteration.
    return root_ref.name != var_cpp


def _lower_do_loop(
    program: BoundProgram,
    arena: GuardArena,
    bnode_records: object,
    syntax: SourceNode,
    int_width: int,
    real_width: int,
    emitted_entities: set[EntityID],
    state: BoundLoweringState,
) -> list[CppStatement]:
    from alforce.lowering.bound_stmt import _DoExitFrame

    cname = source_scalar_str(syntax, "construct_name").strip()
    if cname:
        exit_label = f"f2c_exit_{cname}"
        state.reserved_exit_labels.add(exit_label.lower())
    else:
        while True:
            state.do_exit_counter += 1
            exit_label = f"f2c_exit_do_{state.do_exit_counter}"
            if exit_label.lower() not in state.reserved_exit_labels:
                state.reserved_exit_labels.add(exit_label.lower())
                break
    exit_frame = _DoExitFrame(label=exit_label)
    state.do_exit_stack.append(exit_frame)
    try:
        stmts = _lower_do_loop_impl(
            program, arena, bnode_records, syntax, int_width, real_width,
            emitted_entities, state, cname,
        )
    finally:
        state.do_exit_stack.pop()
    if exit_frame.used and not cname:
        return [*stmts, CppLabel(name=exit_label)]
    return stmts


def _lower_do_loop_impl(
    program: BoundProgram,
    arena: GuardArena,
    bnode_records: object,
    syntax: SourceNode,
    int_width: int,
    real_width: int,
    emitted_entities: set[EntityID],
    state: BoundLoweringState,
    cname: str,
) -> list[CppStatement]:
    body = _lower_body_fields(
        program, arena, source_field(syntax, "body"), int_width, real_width, emitted_entities, state
    )
    terminal_label = source_scalar_int(syntax, "label", 0)
    if terminal_label > 0:
        if not body_has_goto_to(body, terminal_label):
            body = [
                s for s in body
                if not (isinstance(s, CppLabel) and s.label == terminal_label)
            ]
        elif not body_defines_label(body, terminal_label):
            body.append(CppLabel(label=terminal_label))

    is_while = source_scalar_bool(syntax, "is_do_while", False)
    do_domain_g = program.node(syntax.node_id).source_guard
    if is_while:
        wcond_fld = source_single_field(syntax, "while_condition")
        cond_expr = (
            lower_bound_field_expr(
                program, arena, wcond_fld, do_domain_g, int_width, real_width,
                local_vars=state.local_vars or None, optional_bindings=state.optional_bindings,
                non_ptr_shadows=state.non_ptr_shadows,
            )
            if isinstance(wcond_fld, (SourceChild, SourceChoice))
            else CppLiteral(value="true")
        )
        return _wrap_construct_name_while([CppWhile(cond_obj=cond_expr, body=body)], cname)

    hdr_do = program.construct_header(syntax.node_id)
    if hdr_do is not None and hdr_do.do_concurrent_controls:
        ref_id_dc = next(
            (rec for rec in bnode_records if isinstance(rec, ReferenceID)),
            None,
        ) if isinstance(bnode_records, tuple) else None
        bref_dc = program.reference(ref_id_dc) if ref_id_dc is not None else None
        dc_scope = uniform_guarded_value(bref_dc.targets).scope if (bref_dc is not None and bref_dc.targets.cases) else None
        if hdr_do.do_concurrent_mask:
            mask_cpp = _parse_toks_to_cpp(hdr_do.do_concurrent_mask, program, dc_scope, state, int_width, real_width)
            body = [CppIf(cond_obj=mask_cpp, then_body=body)]
        for ctrl_var, s_toks, e_toks, st_toks in reversed(hdr_do.do_concurrent_controls):
            ctrl_cpp = state.local_vars.get(ctrl_var, ctrl_var)
            if ctrl_var not in state.local_vars and dc_scope is not None:
                for ent in program.entities:
                    if ent.entity_id.scope == dc_scope and ent.entity_id.declaration_node is not None:
                        try:
                            dname_e = source_scalar_str(program.node(ent.entity_id.declaration_node).syntax.source, "name").strip().lower()
                        except MissingBoundRecord:
                            continue
                        if dname_e == ctrl_var:
                            ctrl_cpp = program.single_name_for(ent.entity_id).emitted_name
                            break
            s_expr = _parse_toks_to_cpp(s_toks, program, dc_scope, state, int_width, real_width).render()
            e_expr = _parse_toks_to_cpp(e_toks, program, dc_scope, state, int_width, real_width).render()
            st_expr = _parse_toks_to_cpp(st_toks, program, dc_scope, state, int_width, real_width).render() if st_toks else None
            st_unit = _toks_unit_step(st_toks)
            st_cls = _step_sign_class(st_expr)
            if st_cls == "pos":
                incr_dc = f"++{ctrl_cpp}" if st_unit == 1 else f"{ctrl_cpp} += {st_expr}"
                cond_dc: CppExpression = CppBinaryOp(left=CppVariableRef(name=ctrl_cpp), op=" <= ", right=CppLiteral(value=e_expr))
                body = [CppFor(init=f"{ctrl_cpp} = {s_expr}", cond_obj=cond_dc, incr=incr_dc, body=body, iter_var=ctrl_cpp)]
            elif st_cls == "neg":
                incr_dc = f"--{ctrl_cpp}" if st_unit == -1 else f"{ctrl_cpp} += ({st_expr})"
                cond_dc = CppBinaryOp(left=CppVariableRef(name=ctrl_cpp), op=" >= ", right=CppLiteral(value=e_expr))
                body = [CppFor(init=f"{ctrl_cpp} = {s_expr}", cond_obj=cond_dc, incr=incr_dc, body=body, iter_var=ctrl_cpp)]
            else:
                st_val = st_expr or "1"
                cond_dc = CppLiteral(value=f"(({st_val}) > 0 ? {ctrl_cpp} <= ({e_expr}) : {ctrl_cpp} >= ({e_expr}))")
                body = [CppFor(init=f"{ctrl_cpp} = {s_expr}", cond_obj=cond_dc, incr=f"{ctrl_cpp} += ({st_val})", body=body, iter_var=ctrl_cpp)]
        return _wrap_construct_name_for(body, cname)

    var_name = source_scalar_str(syntax, "var_name").strip()
    if not var_name:
        return _wrap_construct_name_while(
            [CppWhile(cond_obj=CppLiteral(value="true"), body=body)], cname
        )

    ref_id = next(
        (rec for rec in bnode_records if isinstance(rec, ReferenceID)),
        None,
    ) if isinstance(bnode_records, tuple) else None
    assert ref_id is not None
    bref = program.reference(ref_id)
    target_eid = uniform_guarded_value(bref.targets)
    var_cpp = program.single_name_for(target_eid).emitted_name
    loop_type_expr: object
    if len(bref.value_type.cases) == 1:
        loop_type_expr = uniform_guarded_value(bref.value_type)
        loop_cpp_type = _type_expr_to_cpp(loop_type_expr, int_width, real_width, program=program)
    else:
        loop_type_expr = guarded_comp_type_or_none(bref.value_type, program.node(syntax.node_id).source_guard, arena)
        _case_sizes = [
            getattr(_type_expr_to_cpp(c.value, int_width, real_width, program=program), "size", 0) or int_width
            for c in bref.value_type.cases
        ]
        loop_cpp_type = CppFundamentalType(name=f"decltype({var_cpp})", size=min(_case_sizes))

    start_fld = source_single_field(syntax, "start")
    end_fld = source_single_field(syntax, "end")
    step_fld = source_single_field(syntax, "step")
    start_s = (
        lower_bound_field_expr(
            program, arena, start_fld, do_domain_g, int_width, real_width,
            local_vars=state.local_vars or None, optional_bindings=state.optional_bindings,
            non_ptr_shadows=state.non_ptr_shadows,
        ).render()
        if isinstance(start_fld, (SourceChild, SourceChoice))
        else "1"
    )
    end_expr = (
        lower_bound_field_expr(
            program, arena, end_fld, do_domain_g, int_width, real_width,
            local_vars=state.local_vars or None, optional_bindings=state.optional_bindings,
            non_ptr_shadows=state.non_ptr_shadows,
        )
        if isinstance(end_fld, (SourceChild, SourceChoice))
        else CppLiteral(value="1")
    )
    end_s = end_expr.render()
    step_s = (
        lower_bound_field_expr(
            program, arena, step_fld, do_domain_g, int_width, real_width,
            local_vars=state.local_vars or None, optional_bindings=state.optional_bindings,
            non_ptr_shadows=state.non_ptr_shadows,
        ).render()
        if isinstance(step_fld, (SourceChild, SourceChoice))
        else None
    )

    step_cls = _step_sign_class(step_s)
    is_real_var = (
        isinstance(loop_type_expr, IntrinsicTypeExpr)
        and loop_type_expr.category is IntrinsicCategory.REAL
    )
    loop_var_size = (
        loop_cpp_type.size
        if isinstance(loop_cpp_type, CppFundamentalType) and loop_cpp_type.size
        else int_width
    )
    eff_int_w = max(int_width, loop_var_size)
    if (
        step_cls == "runtime"
        or is_real_var
        or _do_end_can_reach_model(end_s, step_s, loop_var_size)
    ):
        state.do_trip_counter += 1
        uniq = state.do_trip_counter
        step_n = f"_do_step_{uniq}"
        trip_n = f"_do_trip_{uniq}"
        it_n = f"_do_it_{uniq}"
        step_val_s = step_s if step_s is not None else "1"
        if is_real_var:
            int_t = default_int_type_name(eff_int_w)
            count_t = CppFundamentalType(name=int_t, size=eff_int_w)
            trip_src = f"static_cast<{int_t}>((({end_s}) - ({start_s}) + {step_n}) / {step_n})"
            pre: list[CppStatement] = [
                CppVarDecl(name=it_n, type=count_t),
                CppVarDecl(name=step_n, type=loop_cpp_type),
                CppExprStmt(
                    expr_obj=CppBinaryOp(
                        left=CppVariableRef(name=step_n),
                        op=" = ",
                        right=CppLiteral(value=f"({step_val_s})"),
                    )
                ),
                CppVarDecl(name=trip_n, type=count_t),
                CppExprStmt(
                    expr_obj=CppBinaryOp(
                        left=CppVariableRef(name=trip_n),
                        op=" = ",
                        right=CppLiteral(value=trip_src),
                    )
                ),
                CppIf(
                    cond_obj=CppBinaryOp(
                        left=CppVariableRef(name=trip_n),
                        op=" < ",
                        right=CppLiteral(value="0"),
                    ),
                    then_body=[
                        CppExprStmt(
                            expr_obj=CppBinaryOp(
                                left=CppVariableRef(name=trip_n),
                                op=" = ",
                                right=CppLiteral(value="0"),
                            )
                        )
                    ],
                ),
            ]
            incr_s = f"++{it_n}, {var_cpp} += {step_n}"
        else:
            from alforce.cpp_ir.emitter import emit_type
            count_t = CppFundamentalType(name="std::uint64_t", size=8)
            var_c_t = emit_type(loop_cpp_type) if isinstance(loop_cpp_type, CppFundamentalType) else default_int_type_name(eff_int_w)
            trip_src = (
                f"{do_trip_fn_name()}(static_cast<{var_c_t}>({start_s}), "
                f"static_cast<{var_c_t}>({end_s}), {step_n})"
            )
            pre = [
                CppVarDecl(name=it_n, type=count_t),
                CppVarDecl(name=step_n, type=loop_cpp_type),
                CppExprStmt(
                    expr_obj=CppBinaryOp(
                        left=CppVariableRef(name=step_n),
                        op=" = ",
                        right=CppLiteral(value=f"({step_val_s})"),
                    )
                ),
                CppVarDecl(name=trip_n, type=count_t),
                CppExprStmt(
                    expr_obj=CppBinaryOp(
                        left=CppVariableRef(name=trip_n),
                        op=" = ",
                        right=CppLiteral(value=trip_src),
                    )
                ),
            ]
            incr_s = f"++{it_n}, {var_cpp} = {do_add_fn_name()}({var_cpp}, {step_n})"
        loop = CppFor(
            init=f"{var_cpp} = {start_s}, {it_n} = 0",
            cond_obj=CppBinaryOp(
                left=CppVariableRef(name=it_n),
                op=" < ",
                right=CppVariableRef(name=trip_n),
            ),
            incr=incr_s,
            body=body,
            iter_var=var_cpp,
        )
        return _wrap_construct_name_for([*pre, loop], cname)

    comp_op = " >= " if step_cls == "neg" else " <= "
    incr = f"{var_cpp} += {step_s}" if step_s is not None else f"++{var_cpp}"
    pre_fast: list[CppStatement] = []
    bound_ref: CppExpression = end_expr
    if not _is_compile_time_constant_str(end_s) and not _is_loop_invariant_end(
        program, arena, end_fld, end_expr, body, var_cpp
    ):
        state.do_trip_counter += 1
        end_n = f"_do_end_{state.do_trip_counter}"
        pre_fast = [
            CppVarDecl(
                name=end_n,
                type=CppFundamentalType(name=default_int_type_name(int_width), size=int_width),
            ),
            CppExprStmt(
                expr_obj=CppBinaryOp(
                    left=CppVariableRef(name=end_n),
                    op=" = ",
                    right=end_expr,
                )
            ),
        ]
        bound_ref = CppVariableRef(name=end_n)

    fast_loop = CppFor(
        init=f"{var_cpp} = {start_s}",
        cond_obj=CppBinaryOp(left=CppVariableRef(name=var_cpp), op=comp_op, right=bound_ref),
        incr=incr,
        body=body,
        iter_var=var_cpp,
    )
    return _wrap_construct_name_for([*pre_fast, fast_loop], cname)


def _node_is_character_expr(program: BoundProgram, node_id: NodeID) -> bool:
    texpr = expr_type_in_domain(program, node_id)
    if isinstance(texpr, IntrinsicTypeExpr) and texpr.category is IntrinsicCategory.CHARACTER:
        return True
    bnode = program.node(node_id)
    if isinstance(bnode.records, tuple):
        ref_id = next((rec for rec in bnode.records if isinstance(rec, ReferenceID)), None)
        if ref_id is not None:
            bref = program.reference(ref_id)
            if any(
                isinstance(c.value, IntrinsicTypeExpr)
                and c.value.category is IntrinsicCategory.CHARACTER
                for c in bref.value_type.cases
            ):
                return True
    syntax = bnode.syntax.source
    st = syntax.node_id.structural_path
    tag = str(st[1]) if len(st) > 1 else ""

    if tag == "Literal":
        return source_scalar_str(syntax, "lit_type").strip().upper() in ("CHARACTER", "STRING")
    return False


def _unpack_selector_bounds(mapping: SourceMappingValue) -> tuple[NodeID | None, NodeID | None]:
    low_id: NodeID | None = None
    high_id: NodeID | None = None
    for entry in mapping.entries:
        if entry.key == "low" and isinstance(entry.value, SourceChild):
            low_id = entry.value.node_id
        elif entry.key == "high" and isinstance(entry.value, SourceChild):
            high_id = entry.value.node_id
    return low_id, high_id


def _unpack_case_pairs(
    items: tuple[object, ...],
) -> list[tuple[list[tuple[NodeID | None, NodeID | None]], tuple[object, ...]]]:
    pairs: list[tuple[list[tuple[NodeID | None, NodeID | None]], tuple[object, ...]]] = []
    for item in items:
        if not isinstance(item, SourceSequenceValue) or len(item.items) < 2:
            continue
        sel_seq, body_seq = item.items[0], item.items[1]
        sel_nodes = sel_seq.items if isinstance(sel_seq, SourceSequenceValue) else (sel_seq,)
        sels = [
            _unpack_selector_bounds(m)
            for m in sel_nodes
            if isinstance(m, SourceMappingValue)
        ]
        body_items = body_seq.items if isinstance(body_seq, SourceSequenceValue) else (body_seq,)
        pairs.append((sels, body_items))
    return pairs


def _lower_select_case(
    program: BoundProgram,
    arena: GuardArena,
    syntax: SourceNode,
    int_width: int,
    real_width: int,
    emitted_entities: set[EntityID],
    state: BoundLoweringState,
) -> list[CppStatement]:
    sc_domain_g = program.node(syntax.node_id).source_guard
    expr_fld = source_single_field(syntax, "expression")
    expr_arms = operand_field_arms(program, arena, expr_fld, sc_domain_g)
    if not expr_arms:
        raise ValueError(f"select case under {sc_domain_g} has no live selector arm")
    expr_obj = lower_bound_field_expr(
        program,
        arena,
        expr_fld,
        sc_domain_g,
        int_width,
        real_width,
        local_vars=state.local_vars or None,
        optional_bindings=state.optional_bindings,
        non_ptr_shadows=state.non_ptr_shadows,
    )
    case_pairs = _unpack_case_pairs(source_field(syntax, "cases"))
    default_items = source_field(syntax, "default_body")

    has_open = any(
        low_id is None or high_id is None
        for sels, _ in case_pairs
        for low_id, high_id in sels
    )
    is_char = any(_node_is_character_expr(program, nid_sc) for _g_sc, nid_sc in expr_arms) or any(
        (low_id is not None and _node_is_character_expr(program, low_id))
        or (high_id is not None and _node_is_character_expr(program, high_id))
        for sels, _ in case_pairs
        for low_id, high_id in sels
    )

    def _eval_case_const(bound_nid: NodeID) -> int | bool | None:
        cv = expr_const_in_domain(program, bound_nid)
        if isinstance(cv, (bool, int)):
            return cv
        bn = program.node(bound_nid)
        syn = bn.syntax.source
        sp = syn.node_id.structural_path
        t_tag = str(sp[1]) if len(sp) > 1 else ""
        if t_tag == "Literal":
            lt = source_scalar_str(syn, "lit_type").strip().upper()
            raw_v = source_scalar_str(syn, "value").strip()
            if lt == "INTEGER":
                try:
                    return int(raw_v.split("_", 1)[0])
                except ValueError:
                    return None
            if lt == "LOGICAL":
                low_v = raw_v.lower()
                if low_v in (".true.", "true"):
                    return True
                if low_v in (".false.", "false"):
                    return False
        elif t_tag == "Identifier":
            ref_id = (
                next((r for r in bn.records if isinstance(r, ReferenceID)), None)
                if isinstance(bn.records, tuple)
                else None
            )
            if ref_id is not None:
                eid = guarded_case_value_or_none(program.reference(ref_id).targets, bn.source_guard, arena)
                if eid is not None and program.has_entity(eid):
                    ent = program.entity(eid)
                    if ent.declarations:
                        d_role = guarded_case_value_or_none(ent.declarations[0].role, bn.source_guard, arena)
                        d_cv_gv = program.constant_value(eid)
                        d_cv = (
                            guarded_case_value_or_none(d_cv_gv, bn.source_guard, arena)
                            if d_cv_gv is not None and d_cv_gv.cases
                            else None
                        )
                        if d_role is not None and d_role.parameter and isinstance(d_cv, (bool, int)):
                            return d_cv
        elif t_tag == "UnaryOp":
            op_s = source_scalar_str(syn, "op").strip()
            op_fld = source_single_field(syn, "operand")
            if isinstance(op_fld, SourceChild):
                sub_v = _eval_case_const(op_fld.node_id)
                if type(sub_v) is int:
                    if op_s == "-":
                        return -sub_v
                    if op_s == "+":
                        return sub_v
        elif t_tag == "BinaryOp":
            op_s = source_scalar_str(syn, "op").strip()
            lf = source_single_field(syn, "left")
            rf = source_single_field(syn, "right")
            if isinstance(lf, SourceChild) and isinstance(rf, SourceChild):
                lv = _eval_case_const(lf.node_id)
                rv = _eval_case_const(rf.node_id)
                if type(lv) is int and type(rv) is int:
                    if op_s == "+":
                        return lv + rv
                    if op_s == "-":
                        return lv - rv
                    if op_s == "*":
                        return lv * rv
                    if op_s == "/" and rv != 0:
                        q = abs(lv) // abs(rv)
                        return -q if (lv < 0) != (rv < 0) else q
        return None

    has_nonconst_case = any(
        _eval_case_const(b) is None
        for sels, _ in case_pairs
        for low_id, high_id in sels
        for b in (low_id, high_id)
        if b is not None
    )

    result: list[CppStatement]
    if has_open or is_char or has_nonconst_case:
        state.select_counter += 1
        temp_name = f"_f2c_sw_val_{state.select_counter}"
        if is_char:
            temp_type: CppType = CppFundamentalType(name="auto", size=0)
        else:
            sel_types: list[CppType] = []
            for _arm_g, arm_nid in expr_arms:
                sel_texpr = expr_type_in_domain(program, arm_nid)
                if isinstance(sel_texpr, IntrinsicTypeExpr) and sel_texpr.category in (
                    IntrinsicCategory.INTEGER,
                    IntrinsicCategory.LOGICAL,
                ):
                    sel_types.append(type_expr_to_cpp(sel_texpr, int_width, real_width, program=program))
            if sel_types:
                temp_type = max(sel_types, key=lambda t: getattr(t, "size", 0) or 0)
            else:
                temp_type = CppFundamentalType(name=default_int_type_name(int_width), size=int_width)
        temp_decl = CppVarDecl(name=temp_name, type=temp_type, init_expr=expr_obj)
        expr_ref = CppVariableRef(name=temp_name)
        inner_else: list[CppStatement] = (
            _lower_body_fields(
                program, arena, default_items, int_width, real_width, emitted_entities, state
            )
            if default_items
            else []
        )
        for sels, body_items in reversed(case_pairs):
            body_stmts = _lower_body_fields(
                program, arena, body_items, int_width, real_width, emitted_entities, state
            )
            clauses: list[CppExpression] = []
            for low_id, high_id in sels:
                lo = (
                    lower_bound_expr(
                        program,
                        low_id,
                        int_width,
                        real_width,
                        local_vars=state.local_vars or None,
                        optional_bindings=state.optional_bindings,
                    )
                    if low_id is not None
                    else None
                )
                hi = (
                    lower_bound_expr(
                        program,
                        high_id,
                        int_width,
                        real_width,
                        local_vars=state.local_vars or None,
                        optional_bindings=state.optional_bindings,
                    )
                    if high_id is not None
                    else None
                )
                if lo is not None and hi is not None:
                    if low_id == high_id or lo.render() == hi.render():
                        clauses.append(CppBinaryOp(left=expr_ref, op=" == ", right=lo))
                    else:
                        clauses.append(
                            CppBinaryOp(
                                left=CppBinaryOp(left=expr_ref, op=" >= ", right=lo),
                                op=" && ",
                                right=CppBinaryOp(left=expr_ref, op=" <= ", right=hi),
                            )
                        )
                elif lo is None and hi is not None:
                    clauses.append(CppBinaryOp(left=expr_ref, op=" <= ", right=hi))
                elif lo is not None and hi is None:
                    clauses.append(CppBinaryOp(left=expr_ref, op=" >= ", right=lo))
            if not clauses:
                continue
            cond = clauses[0]
            for cl in clauses[1:]:
                cond = CppBinaryOp(left=cond, op=" || ", right=cl)
            inner_else = [CppIf(cond_obj=cond, then_body=body_stmts, else_body=inner_else)]
        result = [temp_decl, *inner_else]
    else:
        cpp_cases: list[CppCase] = []
        active_do = state.do_exit_stack[-1] if state.do_exit_stack else None
        if active_do is not None:
            active_do.switch_depth += 1
        try:
            for sels, body_items in case_pairs:
                body_stmts = _lower_body_fields(
                    program, arena, body_items, int_width, real_width, emitted_entities, state
                )
                body_stmts.append(CppBreak())

                def _case_bound_text(bound_nid: NodeID) -> str:
                    cv = _eval_case_const(bound_nid)
                    if isinstance(cv, bool):
                        return "true" if cv else "false"
                    if isinstance(cv, int):
                        return str(cv)
                    return lower_bound_expr(
                        program,
                        bound_nid,
                        int_width,
                        real_width,
                        local_vars=state.local_vars or None,
                        optional_bindings=state.optional_bindings,
                    ).render()

                labels: list[str] = []
                for low_id, high_id in sels:
                    assert low_id is not None and high_id is not None
                    lo_txt = _case_bound_text(low_id)
                    hi_txt = _case_bound_text(high_id)
                    labels.append(lo_txt if hi_txt == lo_txt else f"{lo_txt} ... {hi_txt}")
                if labels:
                    cpp_cases.append(CppCase(value=labels[0], body=body_stmts, extra_labels=labels[1:]))
            if default_items:
                def_stmts = _lower_body_fields(
                    program, arena, default_items, int_width, real_width, emitted_entities, state
                )
                cpp_cases.append(CppCase(value="", body=def_stmts, is_default=True))
        finally:
            if active_do is not None:
                active_do.switch_depth -= 1
        result = [CppSwitch(cases=cpp_cases, expr_obj=expr_obj)]

    end_label = source_scalar_int(syntax, "end_label", 0)
    if end_label > 0:
        result.append(CppLabel(label=end_label))
    return result


def _collect_expr_ident_names(program: BoundProgram, nid: NodeID, out: set[str]) -> None:
    """Collect lowercased variable/array names referenced inside *nid*."""
    syn = program.node(nid).syntax.source
    sp = syn.node_id.structural_path
    tag = str(sp[1]) if len(sp) > 1 else ""
    if tag == "ArrayRef":
        arr_parts = source_array_subscripts(syn)
        if arr_parts is not None and arr_parts[0] and arr_parts[0].strip():
            out.add(arr_parts[0].strip().lower())
    elif tag == "SubstringRef":
        from alforce.hir.semantic_builder import source_substring_parts
        sub_parts = source_substring_parts(syn)
        if sub_parts is not None and sub_parts[0] and sub_parts[0].strip():
            out.add(sub_parts[0].strip().lower())
    elif tag == "Identifier":
        nm = (source_scalar_str(syn, "name") or source_scalar_str(syn, "base_name")).strip().lower()
        if nm:
            out.add(nm)
    elif tag == "FunctionCall":
        nm = source_scalar_str(syn, "name").strip().lower()
        if nm:
            out.add(nm)

    def _visit(val: object) -> None:
        if isinstance(val, SourceChild):
            _collect_expr_ident_names(program, val.node_id, out)
        elif isinstance(val, SourceChoice):
            for alt in val.alternatives:
                for sub in alt.items:
                    _visit(sub)
        elif isinstance(val, SourceFieldValueChoice):
            for val_alt in val.alternatives:
                _visit(val_alt.value)
        elif isinstance(val, SourceSequenceValue):
            for seq_sub in val.items:
                _visit(seq_sub)
        elif isinstance(val, SourceMappingValue):
            for entry in val.entries:
                _visit(entry.value)

    for fld in syn.fields:
        for it in fld.items:
            _visit(it)


def _lower_where_elem(
    program: BoundProgram,
    nid: NodeID,
    loop_var: str,
    prelude_stmts: list[CppStatement],
    state: BoundLoweringState,
    int_width: int,
    real_width: int,
    *,
    force_hoist_names: frozenset[str] = frozenset(),
) -> tuple[CppExpression, CppExpression | None]:
    """Lower an expression inside WHERE to an element-wise expression and optional size owner."""
    rank = expr_rank_in_domain(program, nid)
    lvars = state.local_vars or None
    if rank == 0:
        expr = lower_bound_expr(
            program,
            nid,
            int_width,
            real_width,
            local_vars=lvars,
            optional_bindings=state.optional_bindings,
            non_ptr_shadows=state.non_ptr_shadows,
        )
        return expr, None

    syn = program.node(nid).syntax.source
    sp = syn.node_id.structural_path
    tag = str(sp[1]) if len(sp) > 1 else ""

    if tag == "UnaryOp":
        from alforce.lowering.bound_expr import _UNARY_OP_MAP
        op = source_scalar_str(syn, "op").strip().upper()
        op_child = source_single_field(syn, "operand")
        assert isinstance(op_child, SourceChild)
        inner_e, owner = _lower_where_elem(
            program, op_child.node_id, loop_var, prelude_stmts, state, int_width, real_width,
            force_hoist_names=force_hoist_names,
        )
        return CppUnaryOp(op=_UNARY_OP_MAP[op], operand=inner_e), owner

    if tag == "BinaryOp":
        from alforce.lowering.bound_expr import _BINARY_OP_MAP
        op = source_scalar_str(syn, "op").strip().upper()
        lc = source_single_field(syn, "left")
        rc = source_single_field(syn, "right")
        assert isinstance(lc, SourceChild) and isinstance(rc, SourceChild)
        le, lo = _lower_where_elem(
            program, lc.node_id, loop_var, prelude_stmts, state, int_width, real_width,
            force_hoist_names=force_hoist_names,
        )
        re_e, ro = _lower_where_elem(
            program, rc.node_id, loop_var, prelude_stmts, state, int_width, real_width,
            force_hoist_names=force_hoist_names,
        )
        owner = lo or ro
        if op == "**":
            return CppFunctionCall(name=runtime_name("POW"), args=[le, re_e], is_intrinsic=True), owner
        return CppBinaryOp(left=le, op=_BINARY_OP_MAP[op], right=re_e), owner

    arr_e = lower_bound_expr(
        program,
        nid,
        int_width,
        real_width,
        local_vars=lvars,
        optional_bindings=state.optional_bindings,
        non_ptr_shadows=state.non_ptr_shadows,
    )
    flat_idx = CppBinaryOp(left=CppVariableRef(name=loop_var), op=" - ", right=CppLiteral(value="1", lit_type="INTEGER"))
    ident_name = (source_scalar_str(syn, "name") or source_scalar_str(syn, "base_name")).strip().lower()
    if tag == "Identifier" and ident_name not in force_hoist_names:
        return CppMethodCall(target=arr_e, method="flat_elem", args=[flat_idx]), arr_e

    state.where_tmp_counter += 1
    tmp_name = f"_f2c_wtmp_{state.where_tmp_counter}"
    nt = expr_type_in_domain(program, nid)
    if nt is not None:
        from alforce.cpp_ir.emitter import emit_type
        from alforce.type_mapping import arr_type_name
        elem_cpp = emit_type(type_expr_to_cpp(nt, int_width, real_width, program=program))
        tmp_type: CppType = CppNamedType(name=arr_type_name(elem_cpp, rank))
    else:
        tmp_type = CppFundamentalType("auto", 0)
    prelude_stmts.append(
        CppVarDecl(
            name=tmp_name,
            type=tmp_type,
            init_expr=arr_e,
        )
    )
    tmp_ref = CppVariableRef(name=tmp_name)
    return CppMethodCall(target=tmp_ref, method="flat_elem", args=[flat_idx]), tmp_ref


def _lower_where_branch_stmts(
    program: BoundProgram,
    arena: GuardArena,
    items: Sequence[object],
    loop_var: str,
    prelude_stmts: list[CppStatement],
    int_width: int,
    real_width: int,
    emitted_entities: set[EntityID],
    state: BoundLoweringState,
) -> list[CppStatement]:
    """Lower statements inside a WHERE or ELSEWHERE branch."""
    out: list[CppStatement] = []
    flat_idx = CppBinaryOp(left=CppVariableRef(name=loop_var), op=" - ", right=CppLiteral(value="1", lit_type="INTEGER"))

    def _visit(val: object) -> None:
        if isinstance(val, SourceSequenceValue):
            for s in val.items:
                _visit(s)
            return
        if not isinstance(val, SourceChild):
            return
        bnode = program.node(val.node_id)
        syn = bnode.syntax.source
        sp = syn.node_id.structural_path
        tag = str(sp[1]) if len(sp) > 1 else ""
        if tag == "WhereConstruct":
            out.extend(
                _lower_where_construct(
                    program, arena, syn, int_width, real_width, emitted_entities, state, nested=True
                )
            )
            return
        if tag == "Assignment":
            tgt = source_single_field(syn, "target")
            rhs_f = source_single_field(syn, "value")
            assert isinstance(tgt, SourceChild) and isinstance(rhs_f, SourceChild)
            lhs_syn = program.node(tgt.node_id).syntax.source
            lhs_sp = lhs_syn.node_id.structural_path
            lhs_tag = str(lhs_sp[1]) if len(lhs_sp) > 1 else ""
            lhs_names: set[str] = set()
            _collect_expr_ident_names(program, tgt.node_id, lhs_names)
            rhs_names: set[str] = set()
            _collect_expr_ident_names(program, rhs_f.node_id, rhs_names)
            hoist_names = frozenset(lhs_names & rhs_names)
            rhs_elem, _ = _lower_where_elem(
                program, rhs_f.node_id, loop_var, prelude_stmts, state, int_width, real_width,
                force_hoist_names=hoist_names,
            )
            lhs_arr = lower_bound_expr(
                program,
                tgt.node_id,
                int_width,
                real_width,
                local_vars=state.local_vars or None,
                is_lhs=True,
                optional_bindings=state.optional_bindings,
                non_ptr_shadows=state.non_ptr_shadows,
            )
            if lhs_tag == "Identifier":
                lhs_elem: CppExpression = CppMethodCall(target=lhs_arr, method="flat_elem", args=[flat_idx])
            else:
                state.where_tmp_counter += 1
                lhs_tmp = f"_f2c_wlhs_{state.where_tmp_counter}"
                prelude_stmts.append(
                    CppVarDecl(
                        name=lhs_tmp,
                        type=CppReferenceType(pointee_type=CppFundamentalType("auto", 0), is_rvalue=True),
                        init_expr=lhs_arr,
                    )
                )
                lhs_elem = CppMethodCall(target=CppVariableRef(name=lhs_tmp), method="flat_elem", args=[flat_idx])
            assign_plan = program.call_plan_for_node(val.node_id)
            if assign_plan is not None and assign_plan.variant.cases:
                from alforce.hir.semantic_plans import (
                    BoundProcedureTarget,
                    CallVariant,
                    ExternalContract,
                    LinkageKind,
                    PassingKind,
                    ProcedurePlan,
                )
                var_case = guarded_case_value_or_none(assign_plan.variant, bnode.source_guard, program.guard_arena())
                if isinstance(var_case, CallVariant):
                    slot_vals = [lhs_elem, rhs_elem]
                    call_args_w: list[CppExpression] = []
                    len_args_w: list[CppExpression] = []
                    for s_idx, sgv in enumerate(assign_plan.argument_slots):
                        if s_idx >= len(slot_vals):
                            break
                        ac = guarded_case_value_or_none(sgv, bnode.source_guard, program.guard_arena())
                        sv = slot_vals[s_idx]
                        if ac is not None and ac.representation is PassingKind.BY_VALUE:
                            call_args_w.append(sv)
                        else:
                            if not isinstance(sv, (CppVariableRef, CppArrayRef, CppMemberAccess)) and not (
                                isinstance(sv, CppMethodCall) and sv.method == "flat_elem"
                            ):
                                state.where_tmp_counter += 1
                                r_tmp = f"_f2c_wrhs_{state.where_tmp_counter}"
                                tmp_t: CppType = CppFundamentalType("auto", 0)
                                if ac is not None and ac.dummy_rank == 0:
                                    ft_w = ac.dummy_type
                                    if (
                                        isinstance(ft_w, (IntrinsicTypeExpr, DerivedTypeExpr))
                                        and not (
                                            isinstance(ft_w, IntrinsicTypeExpr)
                                            and ft_w.category is IntrinsicCategory.CHARACTER
                                        )
                                        and not (isinstance(ft_w, DerivedTypeExpr) and ft_w.polymorphic)
                                    ):
                                        tmp_t = type_expr_to_cpp(ft_w, int_width, real_width, program=program)
                                out.append(
                                    CppVarDecl(
                                        name=r_tmp,
                                        type=tmp_t,
                                        init_expr=sv,
                                    )
                                )
                                sv = CppVariableRef(name=r_tmp)
                            call_args_w.append(CppF2CArg(inner=sv, int_width=int_width, real_width=real_width))
                        if ac is not None and ac.hidden_char_len_needed:
                            from alforce.type_mapping import f2c_len_type_name
                            len_args_w.append(
                                CppStaticCast(
                                    target_type=f2c_len_type_name(),
                                    inner=CppMethodCall(target=sv, method="size", args=[]),
                                )
                            )
                    all_w_args = [*call_args_w, *len_args_w]
                    if isinstance(var_case.target, BoundProcedureTarget):
                        pplan_w = program.operation(var_case.target.procedure_plan)
                        if isinstance(pplan_w, ProcedurePlan) and pplan_w.linkage is LinkageKind.INTERNAL:
                            inv_w: CppExpression = CppFunctionCall(
                                name=program.single_name_for(var_case.target.entity).emitted_name,
                                args=all_w_args,
                            )
                        else:
                            abi_n_w = pplan_w.fixed_abi_name if isinstance(pplan_w, ProcedurePlan) else program.single_name_for(var_case.target.entity).emitted_name
                            inv_w = CppF2CAbiCall(name="", symbol=DEFAULT_TARGET.source_symbol(abi_n_w), args=all_w_args)
                    elif isinstance(var_case.target, ExternalContract):
                        inv_w = CppF2CAbiCall(name="", symbol=DEFAULT_TARGET.source_symbol(var_case.target.fixed_abi_name), args=all_w_args)
                    else:
                        inv_w = CppBinaryOp(left=lhs_elem, op=" = ", right=rhs_elem)
                    if isinstance(inv_w, (CppFunctionCall, CppF2CAbiCall)):
                        out.append(CppExprStmt(expr_obj=inv_w))
                        return
            out.append(CppExprStmt(expr_obj=CppBinaryOp(left=lhs_elem, op=" = ", right=rhs_elem)))
            return
        from alforce.lowering.bound_stmt import lower_bound_body_item
        lower_bound_body_item(program, arena, val, int_width, real_width, emitted_entities, out, state=state)

    for it in items:
        _visit(it)
    return out


def _find_descendant_scope(program: BoundProgram, root: object) -> ScopeID | None:
    """Find the enclosing ScopeID from any ReferenceID under *root*."""
    stack: list[object] = [root]
    while stack:
        cur = stack.pop()
        if isinstance(cur, SourceChild):
            bn = program.node(cur.node_id)
            if isinstance(bn.records, tuple):
                for rec in bn.records:
                    if isinstance(rec, ReferenceID) and program.reference(rec).targets.cases:
                        return uniform_guarded_value(program.reference(rec).targets).scope
            for fld in bn.syntax.source.fields:
                stack.extend(fld.items)
        elif isinstance(cur, SourceSequenceValue):
            stack.extend(cur.items)
        elif isinstance(cur, SourceChoice):
            for alt in cur.alternatives:
                stack.extend(alt.items)
        elif isinstance(cur, SourceFieldValueChoice):
            for valt in cur.alternatives:
                stack.append(valt.value)
        elif isinstance(cur, SourceMappingValue):
            for me in cur.entries:
                stack.append(me.value)
    return None


def _lower_where_construct(
    program: BoundProgram,
    arena: GuardArena,
    syntax: SourceNode,
    int_width: int,
    real_width: int,
    emitted_entities: set[EntityID],
    state: BoundLoweringState,
    *,
    nested: bool = False,
) -> list[CppStatement]:
    """Lower a WHERE / ELSEWHERE construct to CppWhereStmt."""
    loop_var = "_f2c_wi"
    prelude: list[CppStatement] = []
    where_g = program.node(syntax.node_id).source_guard
    mask_f = source_single_field(syntax, "mask_expr")
    mask_arms = operand_field_arms(program, arena, mask_f, where_g)
    if not mask_arms:
        raise ValueError(f"where construct under {where_g} has no live mask arm")
    mask_node_id = mask_arms[0][1]
    mask_elem, size_owner = _lower_where_elem(
        program, mask_node_id, loop_var, prelude, state, int_width, real_width
    )
    body_stmts = _lower_where_branch_stmts(
        program, arena, source_field(syntax, "body"), loop_var, prelude, int_width, real_width, emitted_entities, state
    )
    elsewhere_list: list[CppElsewhere] = []
    hdr_w = program.construct_header(syntax.node_id)
    if hdr_w is not None and hdr_w.where_elsewhere_headers:
        w_scope = _find_descendant_scope(program, mask_f)
        if w_scope is None:
            for b_it in source_field(syntax, "body"):
                w_scope = _find_descendant_scope(program, b_it)
                if w_scope is not None:
                    break
        ew_hdrs = sorted(hdr_w.where_elsewhere_headers, key=lambda x: x[0])
        grouped: list[list[object]] = [[] for _ in ew_hdrs]

        def _item_start_line(ew_obj: object) -> int:
            if isinstance(ew_obj, SourceChild):
                return program.node(ew_obj.node_id).syntax.source.origin.source_span.start_line
            if isinstance(ew_obj, SourceSequenceValue):
                for sub_o in ew_obj.items:
                    ln_o = _item_start_line(sub_o)
                    if ln_o > 0:
                        return ln_o
            return 0

        for ew_item in source_field(syntax, "elsewhere_body"):
            ln_it = _item_start_line(ew_item)
            tgt_grp = 0
            for gi, (hdr_ln, _hdr_toks) in enumerate(ew_hdrs):
                if ln_it >= hdr_ln:
                    tgt_grp = gi
            grouped[tgt_grp].append(ew_item)

        for (_hdr_ln, hdr_toks), grp_items in zip(ew_hdrs, grouped):
            ew_stmts = _lower_where_branch_stmts(
                program, arena, grp_items, loop_var, prelude, int_width, real_width, emitted_entities, state
            )
            if hdr_toks:
                owner_box: list[CppExpression] = []
                ew_mask_expr = _parse_toks_to_cpp(
                    hdr_toks,
                    program,
                    w_scope,
                    state,
                    int_width,
                    real_width,
                    where_loop_var=loop_var,
                    where_size_owner=owner_box,
                )
                if size_owner is None and owner_box:
                    size_owner = owner_box[0]
                elsewhere_list.append(CppElsewhere(mask=ew_mask_expr.render(), body=ew_stmts))
            else:
                elsewhere_list.append(CppElsewhere(mask=None, body=ew_stmts))
    else:
        unmasked_ew_items: list[SourceChild] = []

        def _flush_unmasked_ew() -> None:
            if unmasked_ew_items:
                ew_stmts = _lower_where_branch_stmts(
                    program, arena, unmasked_ew_items, loop_var, prelude, int_width, real_width, emitted_entities, state
                )
                elsewhere_list.append(CppElsewhere(mask=None, body=ew_stmts))
                unmasked_ew_items.clear()

        for ew_item in source_field(syntax, "elsewhere_body"):
            if isinstance(ew_item, SourceChild):
                unmasked_ew_items.append(ew_item)
            elif isinstance(ew_item, SourceSequenceValue) and len(ew_item.items) >= 2:
                cond_v, ew_body_v = ew_item.items[0], ew_item.items[1]
                if isinstance(cond_v, SourceChild):
                    _flush_unmasked_ew()
                    ew_mask_e, ew_owner = _lower_where_elem(
                        program, cond_v.node_id, loop_var, prelude, state, int_width, real_width
                    )
                    if size_owner is None:
                        size_owner = ew_owner
                    ew_stmts = _lower_where_branch_stmts(
                        program, arena, (ew_body_v,), loop_var, prelude, int_width, real_width, emitted_entities, state
                    )
                    elsewhere_list.append(CppElsewhere(mask=ew_mask_e.render(), body=ew_stmts))
                elif isinstance(ew_body_v, SourceChild):
                    unmasked_ew_items.append(ew_body_v)
                else:
                    _flush_unmasked_ew()
                    ew_stmts = _lower_where_branch_stmts(
                        program, arena, (ew_body_v,), loop_var, prelude, int_width, real_width, emitted_entities, state
                    )
                    elsewhere_list.append(CppElsewhere(mask=None, body=ew_stmts))
        _flush_unmasked_ew()

    loop_bound = ""
    if not nested and size_owner is not None:
        loop_bound = CppStaticCast(
            target_type="int",
            inner=CppMethodCall(target=size_owner, method="size"),
        ).render()

    return [
        CppWhereStmt(
            loop_bound=loop_bound,
            mask_var=mask_elem.render(),
            loop_var=loop_var,
            prelude=prelude,
            int_width=int_width,
            body=body_stmts,
            elsewhere=elsewhere_list,
        )
    ]


def _try_lower_elem_substr_write(
    program: BoundProgram,
    tgt_syn_raw: SourceNode,
    val_node_id: NodeID,
    lhs_lvars: Mapping[str, str] | None,
    rhs_lvars: Mapping[str, str] | None,
    int_width: int,
    real_width: int,
    active_state: BoundLoweringState,
) -> list[CppStatement] | None:
    """Lower CHARACTER array-section substring assignment to ``ELEM_SUBSTR_WRITE``."""
    from alforce.hir.semantic_builder import source_substring_parts

    sp_parts = source_substring_parts(tgt_syn_raw)
    if sp_parts is None or sp_parts[1] is None or expr_rank_in_domain(program, sp_parts[1]) <= 0:
        return None
    _bn, base_tid, lo_nid, hi_nid = sp_parts
    assert base_tid is not None
    sec_e = lower_bound_expr(
        program,
        base_tid,
        int_width,
        real_width,
        local_vars=lhs_lvars,
        is_lhs=True,
        optional_bindings=active_state.optional_bindings,
        non_ptr_shadows=active_state.non_ptr_shadows,
    )
    lo_e = (
        lower_bound_expr(program, lo_nid, int_width, real_width, local_vars=lhs_lvars, optional_bindings=active_state.optional_bindings)
        if lo_nid is not None
        else CppLiteral(value="1", lit_type="INTEGER")
    )
    hi_e = (
        lower_bound_expr(program, hi_nid, int_width, real_width, local_vars=lhs_lvars, optional_bindings=active_state.optional_bindings)
        if hi_nid is not None
        else CppLiteral(value="-1", lit_type="INTEGER")
    )
    rhs_es = lower_bound_expr(
        program,
        val_node_id,
        int_width,
        real_width,
        local_vars=rhs_lvars,
        optional_bindings=active_state.optional_bindings,
        non_ptr_shadows=active_state.non_ptr_shadows,
    )
    return [
        CppExprStmt(
            expr_obj=CppFunctionCall(
                name=runtime_name("ELEM_SUBSTR_WRITE", int_width, real_width),
                args=[sec_e, lo_e, hi_e, rhs_es],
                is_intrinsic=True,
            )
        )
    ]


def _lower_forall_construct(
    program: BoundProgram,
    arena: GuardArena,
    syntax: SourceNode,
    int_width: int,
    real_width: int,
    emitted_entities: set[EntityID],
    state: BoundLoweringState,
) -> list[CppStatement]:
    """Lower a FORALL construct/statement to CppForallStmt with self-aliasing snapshot."""
    from dataclasses import replace as _dc_replace_fa

    indices: list[CppForallIndex] = []
    fa_lvars = dict(state.local_vars)
    hdr_fa = program.construct_header(syntax.node_id)
    if hdr_fa is not None and hdr_fa.forall_controls:
        fa_scope: ScopeID | None = None
        for b_item in source_field(syntax, "body"):
            if isinstance(b_item, SourceChild):
                b_recs = program.node(b_item.node_id).records
                for rec_f in (b_recs if isinstance(b_recs, tuple) else ()):
                    if isinstance(rec_f, ReferenceID) and program.reference(rec_f).targets.cases:
                        fa_scope = uniform_guarded_value(program.reference(rec_f).targets).scope
                        break
            if fa_scope is not None:
                break
        for vname, s_toks, e_toks, st_toks in hdr_fa.forall_controls:
            start_s = _parse_toks_to_cpp(s_toks, program, fa_scope, state, int_width, real_width).render() if s_toks else "1"
            end_s = _parse_toks_to_cpp(e_toks, program, fa_scope, state, int_width, real_width).render() if e_toks else "1"
            step_s = _parse_toks_to_cpp(st_toks, program, fa_scope, state, int_width, real_width).render() if st_toks else "1"
            indices.append(CppForallIndex(var=vname, start=start_s, end=end_s, step=step_s))
            fa_lvars[vname] = vname
    else:
        for idx_item in source_field(syntax, "indices"):
            if not isinstance(idx_item, SourceSequenceValue):
                continue
            parts = idx_item.items
            if not parts or not isinstance(parts[0], SourceScalarValue) or not isinstance(parts[0].value, str):
                continue
            vname = parts[0].value.strip().lower()
            start_s = (
                lower_bound_expr(program, parts[1].node_id, int_width, real_width, local_vars=state.local_vars or None, optional_bindings=state.optional_bindings).render()
                if len(parts) > 1 and isinstance(parts[1], SourceChild)
                else "1"
            )
            end_s = (
                lower_bound_expr(program, parts[2].node_id, int_width, real_width, local_vars=state.local_vars or None, optional_bindings=state.optional_bindings).render()
                if len(parts) > 2 and isinstance(parts[2], SourceChild)
                else "1"
            )
            step_s = (
                lower_bound_expr(program, parts[3].node_id, int_width, real_width, local_vars=state.local_vars or None, optional_bindings=state.optional_bindings).render()
                if len(parts) > 3 and isinstance(parts[3], SourceChild)
                else "1"
            )
            indices.append(CppForallIndex(var=vname, start=start_s, end=end_s, step=step_s))
            fa_lvars[vname] = vname

    fa_state = _dc_replace_fa(state, local_vars=fa_lvars)
    mask_s: str | None = None
    mask_f = source_single_field(syntax, "mask")
    if isinstance(mask_f, SourceChild):
        mask_s = lower_bound_expr(
            program, mask_f.node_id, int_width, real_width, local_vars=fa_lvars or None, optional_bindings=state.optional_bindings
        ).render()

    prelude_snaps: list[CppStatement] = []
    snap_map: dict[str, str] = {}
    body_stmts: list[CppStatement] = []
    for item in source_field(syntax, "body"):
        if isinstance(item, SourceChild):
            sn = program.node(item.node_id).syntax.source
            sp = sn.node_id.structural_path
            stag = str(sp[1]) if len(sp) > 1 else ""
            if stag == "Assignment":
                tgt_f = source_single_field(sn, "target")
                val_f = source_single_field(sn, "value")
                if isinstance(tgt_f, SourceChild) and isinstance(val_f, SourceChild):
                    lhs_names: set[str] = set()
                    lhs_sub_names: set[str] = set()
                    rhs_names: set[str] = set()
                    _collect_expr_ident_names(program, tgt_f.node_id, lhs_names)
                    _collect_lhs_subscript_names(program, tgt_f.node_id, lhs_sub_names)
                    _collect_expr_ident_names(program, val_f.node_id, rhs_names)
                    alias_names = sorted(
                        n for n in (lhs_names & (rhs_names | lhs_sub_names))
                        if n not in snap_map and n not in fa_lvars
                    )
                    for aname in alias_names:
                        state.forall_tmp_counter += 1
                        sname = f"_f2c_fa_{aname}_{state.forall_tmp_counter}"
                        snap_map[aname] = sname
                        prelude_snaps.append(
                            CppVarDecl(
                                name=sname,
                                type=CppFundamentalType("auto", 0),
                                init_expr=CppVariableRef(name=aname),
                            )
                        )
                    if snap_map:
                        rhs_lvars = {**fa_lvars, **snap_map}
                        snap_rev = {v: fa_lvars.get(k, k) for k, v in snap_map.items()}
                        tgt_sn_fa = program.node(tgt_f.node_id).syntax.source
                        tgt_sp_fa = tgt_sn_fa.node_id.structural_path
                        if str(tgt_sp_fa[1] if len(tgt_sp_fa) > 1 else "") == "SubstringRef":
                            esw = _try_lower_elem_substr_write(
                                program,
                                tgt_sn_fa,
                                val_f.node_id,
                                fa_lvars or None,
                                rhs_lvars or None,
                                int_width,
                                real_width,
                                active_state=fa_state,
                            )
                            if esw is not None:
                                body_stmts.extend(esw)
                                continue
                        lhs_e = _swap_forall_outer_lhs_name(
                            lower_bound_expr(
                                program, tgt_f.node_id, int_width, real_width,
                                local_vars=rhs_lvars or None, is_lhs=True,
                                optional_bindings=state.optional_bindings,
                            ),
                            snap_rev,
                        )
                        rhs_e = lower_bound_expr(
                            program, val_f.node_id, int_width, real_width,
                            local_vars=rhs_lvars or None,
                            optional_bindings=state.optional_bindings,
                        )
                        body_stmts.append(CppExprStmt(expr_obj=CppBinaryOp(left=lhs_e, op=" = ", right=rhs_e)))
                        continue
        from alforce.lowering.bound_stmt import lower_bound_body_item
        lower_bound_body_item(program, arena, item, int_width, real_width, emitted_entities, body_stmts, state=fa_state)

    fa_stmt = CppForallStmt(indices=indices, mask_var=mask_s, body=body_stmts, int_width=int_width)
    if prelude_snaps:
        return [CppCompound(stmts=[*prelude_snaps, fa_stmt])]
    return [fa_stmt]


def _is_associate_lvalue_target(program: BoundProgram, anode: SourceNode, tgt_id: NodeID) -> bool:
    """Return True if an ASSOCIATE selector denotes a modifiable variable/element."""
    tsyn = program.node(tgt_id).syntax.source
    if source_scalar_bool(anode, "selector_parenthesized", False) or source_scalar_bool(
        tsyn, "parenthesized", False
    ):
        return False
    tsp = tsyn.node_id.structural_path
    ttag = str(tsp[1]) if len(tsp) > 1 else ""
    if ttag == "Identifier":
        return True
    if ttag == "MemberAccess":
        return True
    if ttag == "ArrayRef":
        arr_parts = source_array_subscripts(tsyn)
        if arr_parts is not None and any(sub.is_range or getattr(sub, "is_vector", False) for sub in arr_parts[1]):
            return False
        tgt_t_ar = expr_type_in_domain(program, tgt_id)
        if isinstance(tgt_t_ar, UnlimitedPolymorphicTypeExpr) or (
            isinstance(tgt_t_ar, DerivedTypeExpr) and tgt_t_ar.polymorphic
        ):
            return False
        return True
    if ttag == "FunctionCall":
        bnode = program.node(tgt_id)
        if isinstance(bnode.records, tuple) and any(isinstance(r, ReferenceID) for r in bnode.records):
            tgt_t_fc = expr_type_in_domain(program, tgt_id)
            if isinstance(tgt_t_fc, UnlimitedPolymorphicTypeExpr) or (
                isinstance(tgt_t_fc, DerivedTypeExpr) and tgt_t_fc.polymorphic
            ):
                return False
            return expr_rank_in_domain(program, tgt_id) == 0
        return False
    return False


def _is_scalar_ptr_selector(
    program: BoundProgram,
    tgt_id: NodeID,
    source_guard: GuardID,
    non_ptr_shadows: frozenset[str],
) -> bool:
    """Return True if *tgt_id* evaluates to an un-dereferenced ``f2c::scalar_ptr<T>``."""
    if expr_rank_in_domain(program, tgt_id) != 0:
        return False
    tgt_t = expr_type_in_domain(program, tgt_id)
    if isinstance(tgt_t, UnlimitedPolymorphicTypeExpr) or (
        isinstance(tgt_t, DerivedTypeExpr) and tgt_t.polymorphic
    ):
        return False
    if isinstance(tgt_t, IntrinsicTypeExpr) and tgt_t.category is IntrinsicCategory.CHARACTER:
        return False
    bnode = program.node(tgt_id)
    syn = bnode.syntax.source
    sp = syn.node_id.structural_path
    tag = str(sp[1]) if len(sp) > 1 else ""
    if tag == "Identifier":
        iname = (source_scalar_str(syn, "name") or source_scalar_str(syn, "base_name")).strip().lower()
        if iname in non_ptr_shadows:
            return False
        ref_id = (
            next((r for r in bnode.records if isinstance(r, ReferenceID)), None)
            if isinstance(bnode.records, tuple)
            else None
        )
        if ref_id is None:
            return False
        bref = program.reference(ref_id)
        if not bref.targets.cases:
            return False
        eid = guarded_case_value(bref.targets, source_guard, program.guard_arena())
        decls = program.entity(eid).declarations
        if not decls:
            return False
        role = guarded_case_value_or_none(decls[0].role, source_guard, program.guard_arena())
        return bool(role is not None and (role.allocatable or role.pointer))
    if tag == "MemberAccess":
        base_f = source_single_field(syn, "target")
        mname = source_scalar_str(syn, "member").strip().lower()
        if not isinstance(base_f, SourceChild) or not mname:
            return False
        base_t = expr_type_in_domain(program, base_f.node_id)
        if not isinstance(base_t, DerivedTypeExpr):
            return False
        comp = None
        queue = [base_t.type_id]
        seen_t: set[TypeID] = set()
        while queue and comp is None:
            tid = queue.pop(0)
            if tid in seen_t:
                continue
            seen_t.add(tid)
            layout = program.type_layout(tid)
            comp = next(
                (
                    mc.value
                    for mgv in layout.members
                    for mc in mgv.cases
                    if source_scalar_str(
                        program.node(mc.value.entity.declaration_node).syntax.source, "name"
                    ).strip().lower() == mname
                ),
                None,
            )
            for p_gv in layout.parent_types:
                if p_gv.cases:
                    queue.append(guarded_case_value(p_gv, source_guard, program.guard_arena()))
        if comp is None:
            return False
        decls = program.entity(comp.entity).declarations
        if not decls:
            return False
        role = guarded_case_value_or_none(decls[0].role, source_guard, program.guard_arena())
        return bool(role is not None and (role.allocatable or role.pointer) and not role.polymorphic)
    return False


def _collect_selector_ref_names(program: BoundProgram, root_id: NodeID) -> set[str]:
    names: set[str] = set()
    stack: list[object] = [SourceChild(root_id)]
    while stack:
        it = stack.pop()
        if isinstance(it, SourceChild):
            sn = program.node(it.node_id).syntax.source
            sp = sn.node_id.structural_path
            stag = str(sp[1]) if len(sp) > 1 else ""
            if stag in ("Identifier", "ArrayRef", "FunctionCall"):
                raw_n = (source_scalar_str(sn, "name") or source_scalar_str(sn, "base_name")).strip().lower()
                if raw_n:
                    names.add(raw_n)
            for fld in sn.fields:
                stack.extend(fld.items)
        elif isinstance(it, SourceSequenceValue):
            stack.extend(it.items)
        elif isinstance(it, SourceMappingValue):
            stack.extend(me.value for me in it.entries)
        elif isinstance(it, SourceChoice):
            for alt in it.alternatives:
                stack.extend(alt.items)
        elif isinstance(it, SourceFieldValueChoice):
            for valt in it.alternatives:
                stack.append(valt.value)
    return names


def _as_elem_substr_view(expr: CppExpression, int_width: int, real_width: int) -> CppExpression:
    """Convert owning ``ELEM_SUBSTR``/``ELEM_SUBSTR_FROM`` calls to ``ELEM_SUBSTR_VIEW``."""
    elem_sub_name = runtime_name("ELEM_SUBSTR", int_width, real_width)
    elem_sub_from_name = runtime_name("ELEM_SUBSTR_FROM", int_width, real_width)
    if isinstance(expr, CppFunctionCall) and expr.name in (elem_sub_name, elem_sub_from_name):
        view_args = (
            list(expr.args)
            if expr.name == elem_sub_name
            else [expr.args[0], expr.args[1], CppLiteral(value="-1", lit_type="INTEGER")]
        )
        return CppFunctionCall(
            name=runtime_name("ELEM_SUBSTR_VIEW", int_width, real_width),
            args=view_args,
            is_intrinsic=True,
        )
    return expr


def _expr_descriptor_info(
    program: BoundProgram,
    arena: GuardArena,
    guard: GuardID,
    nid_d: NodeID,
) -> tuple[bool, bool, bool]:
    """Return ``(is_allocatable, is_pointer, is_assumed_shape_dummy)`` for *nid_d*."""
    bn_d = program.node(nid_d)
    syn_d = bn_d.syntax.source
    tag_d = str(syn_d.node_id.structural_path[1]) if len(syn_d.node_id.structural_path) > 1 else ""
    t_eids: list[EntityID] = []
    if tag_d == "Identifier":
        r_id = next((r for r in bn_d.records if isinstance(r, ReferenceID)), None) if isinstance(bn_d.records, tuple) else None
        if r_id is not None and program.reference(r_id).targets.cases:
            for tc in program.reference(r_id).targets.cases:
                if arena.satisfiable(arena.and_(guard, tc.guard)) is not Proof.NO:
                    t_eids.append(tc.value)
    elif tag_d in ("MemberAccess", "MemberArrayRef"):
        from alforce.lowering._stmt_alloc_ptr import _member_component_entity
        m_eid = _member_component_entity(program, syn_d, guard)
        if m_eid is not None:
            t_eids.append(m_eid)
    elif tag_d == "FunctionCall":
        cp_d = program.call_plan_for_node(nid_d)
        if cp_d is not None and cp_d.variant.cases:
            for vc in cp_d.variant.cases:
                if arena.satisfiable(arena.and_(guard, vc.guard)) is not Proof.NO:
                    res_ent = getattr(vc.value.result, "entity", None)
                    if isinstance(res_ent, EntityID):
                        t_eids.append(res_ent)
    is_alloc = False
    is_ptr = False
    is_ashape_dummy = False
    for t_eid in t_eids:
        if not program.has_entity(t_eid):
            continue
        decls_d = program.entity(t_eid).declarations
        if not decls_d:
            continue
        role_cases = [
            rc for rc in decls_d[0].role.cases
            if arena.satisfiable(arena.and_(guard, rc.guard)) is not Proof.NO
        ]
        shape_cases = [
            sc for sc in decls_d[0].shape.cases
            if arena.satisfiable(arena.and_(guard, sc.guard)) is not Proof.NO
        ]
        if any(rc.value.allocatable for rc in role_cases):
            is_alloc = True
        if any(rc.value.pointer for rc in role_cases):
            is_ptr = True
        if any(rc.value.dummy for rc in role_cases) and any(
            isinstance(sc.value, ShapeSpec)
            and any(
                fc.value is ShapeForm.ASSUMED_SHAPE
                and arena.satisfiable(arena.and_(arena.and_(guard, sc.guard), fc.guard)) is not Proof.NO
                for fc in sc.value.form.cases
            )
            for sc in shape_cases
        ):
            is_ashape_dummy = True
    return is_alloc, is_ptr, is_ashape_dummy


def _lower_associate_construct(
    program: BoundProgram,
    arena: GuardArena,
    syntax: SourceNode,
    int_width: int,
    real_width: int,
    emitted_entities: set[EntityID],
    state: BoundLoweringState,
) -> list[CppStatement]:
    """Lower an ASSOCIATE ... END ASSOCIATE construct to a CppCompound scope."""
    from dataclasses import replace as _dc_replace_as

    decls: list[CppStatement] = []
    assoc_lvars = dict(state.local_vars)
    assoc_non_ptr_shadows = set(state.non_ptr_shadows)
    assoc_entity_names = set(state.assoc_entities)
    assoc_conform_names = set(state.assoc_conform_entities)
    assoc_pairs: list[tuple[str, SourceNode, NodeID]] = []
    selector_names: set[str] = set()
    for assoc_item in source_field(syntax, "associations"):
        if not isinstance(assoc_item, SourceChild):
            continue
        anode = program.node(assoc_item.node_id).syntax.source
        aname = source_scalar_str(anode, "name").strip().lower()
        tgt_f = source_single_field(anode, "target")
        if not aname or not isinstance(tgt_f, SourceChild):
            continue
        assoc_pairs.append((aname, anode, tgt_f.node_id))
        selector_names.update(_collect_selector_ref_names(program, tgt_f.node_id))

    for idx, (aname, anode, tgt_nid) in enumerate(assoc_pairs):
        tgt_expr = lower_bound_expr(
            program,
            tgt_nid,
            int_width,
            real_width,
            local_vars=state.local_vars or None,
            optional_bindings=state.optional_bindings,
            non_ptr_shadows=state.non_ptr_shadows,
        )
        is_paren_sel = source_scalar_bool(anode, "selector_parenthesized", False) or source_scalar_bool(
            program.node(tgt_nid).syntax.source, "parenthesized", False
        )
        is_lv = _is_associate_lvalue_target(program, anode, tgt_nid) and not isinstance(
            tgt_expr, (CppFunctionCall, CppSliceRef, CppSubstringRef)
        )
        if not is_paren_sel:
            tgt_expr = _as_elem_substr_view(tgt_expr, int_width, real_width)
        elif expr_rank_in_domain(program, tgt_nid) > 0:
            tgt_t_sel = expr_type_in_domain(program, tgt_nid)
            if not (
                isinstance(tgt_t_sel, UnlimitedPolymorphicTypeExpr)
                or (isinstance(tgt_t_sel, DerivedTypeExpr) and tgt_t_sel.polymorphic)
            ):
                tgt_expr = CppMethodCall(target=tgt_expr, method="to_arr", args=[])
        sel_t_cf = expr_type_in_domain(program, tgt_nid)
        sel_is_poly = isinstance(sel_t_cf, UnlimitedPolymorphicTypeExpr) or (
            isinstance(sel_t_cf, DerivedTypeExpr) and sel_t_cf.polymorphic
        )
        is_poly_assoc = is_lv and sel_is_poly
        if is_poly_assoc:
            from alforce.abi.names import poly_assoc_fn_name

            tgt_expr = CppFunctionCall(
                name=poly_assoc_fn_name(),
                args=[tgt_expr],
            )
            assoc_non_ptr_shadows.discard(aname)
        elif is_lv and _is_scalar_ptr_selector(
            program, tgt_nid, program.node(tgt_nid).source_guard, state.non_ptr_shadows
        ):
            tgt_expr = CppUnaryOp(
                op="*",
                operand=CppMethodCall(target=tgt_expr, method="data", args=[]),
            )
            assoc_non_ptr_shadows.add(aname)
        else:
            assoc_non_ptr_shadows.discard(aname)
        safe_aname = (
            f"_f2c_assoc_{aname}_{idx}"
            if (aname in selector_names or aname in state.local_vars)
            else aname
        )
        decl_type: CppType = (
            CppReferenceType(pointee_type=CppFundamentalType("auto", 0))
            if (is_lv and not is_poly_assoc)
            else CppFundamentalType("auto", 0)
        )
        decls.append(
            CppVarDecl(
                name=safe_aname,
                type=decl_type,
                is_shadow=True,
                init_expr=tgt_expr,
            )
        )
        assoc_lvars[aname] = safe_aname
        assoc_entity_names.add(aname)
        assoc_entity_names.add(safe_aname)
        sel_alloc, sel_ptr, sel_ashape = _expr_descriptor_info(program, arena, program.node(tgt_nid).source_guard, tgt_nid)
        if (
            is_lv
            and not is_paren_sel
            and expr_rank_in_domain(program, tgt_nid) > 0
            and not sel_is_poly
            and (sel_alloc or sel_ptr or sel_ashape)
        ):
            assoc_conform_names.add(aname)
            assoc_conform_names.add(safe_aname)

    assoc_state = _dc_replace_as(
        state,
        local_vars=assoc_lvars,
        non_ptr_shadows=frozenset(assoc_non_ptr_shadows),
        assoc_entities=frozenset(assoc_entity_names),
        assoc_conform_entities=frozenset(assoc_conform_names),
    )
    body_stmts = _lower_body_fields(
        program, arena, source_field(syntax, "body"), int_width, real_width, emitted_entities, assoc_state
    )
    out: list[CppStatement] = [CppCompound(stmts=decls + body_stmts)]
    end_label = source_scalar_int(syntax, "end_label", 0)
    if end_label > 0:
        out.append(CppLabel(label=end_label))
    return out
