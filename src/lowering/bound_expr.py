"""Post-seal expression lowering from BoundProgram + SourceNode into CppExpression."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextvars import ContextVar
from dataclasses import replace as _dc_replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from src.lowering.bound_context import OptionalBindings

from src.abi.names import (
    char_value_fn_name,
    complex_ctor_name,
    default_int_type_name,
    default_logical_type_name,
    default_real_type_name,
    int_cast_type_name,
    real_cast_type_name,
)
from src.cpp_ir.expressions import (
    CppAggregateInit,
    CppBinaryOp,
    CppConditional,
    CppExpression,
    CppFunctionCall,
    CppInitializerList,
    CppLiteral,
    CppMemberAccess,
    CppMethodCall,
    CppParenExpr,
    CppReinterpretCast,
    CppStaticCast,
    CppStringLiteral,
    CppSubscript,
    CppSubstringRef,
    CppUnaryOp,
    CppVariableRef,
)
from src.cpp_ir.transform import constant_fold_string_concat
from src.hir.bound_program import BoundProgram
from src.hir.guards import GuardArena, Proof
from src.lowering.bound_guards import (
    expr_const_in_domain,
    expr_rank_in_domain,
    expr_type_in_domain,
    guarded_case_value,
    guarded_case_value_or_none,
    guarded_comp_type_or_none,
    shape_state_rank,
)
from src.hir.semantic_builder import (
    source_array_subscripts,
    source_field,
    source_actual_variants,
    source_has_guarded_actuals,
    source_scalar_bool,
    source_scalar_str,
    source_single_field,
)
from src.hir.semantic_plans import Initializer, IntrinsicCallPlan, ShapeSpec
from src.hir.semantic_values import (
    ConstArrayValue,
    DerivedTypeExpr,
    EntityID,
    EntityKind,
    GuardID,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NodeID,
    PlanFamily,
    PlanID,
    ReferenceID,
    ScalarConstValue,
    SemanticConstValue,
    StorageID,
    StorageKind,
    TypeExpr,
    TypeID,
    UnlimitedPolymorphicTypeExpr,
)
from src.hir.source_model import (
    ActualKeywordToken,
    SourceActual,
    SourceChild,
    SourceLiteralKindForm,
    SourceLiteralKindSite,
    SourceLiteralKindSyntax,
    SourceNode,
    SourceScalarValue,
    SourceSequenceValue,
)
from src.intrinsics import (
    BOZ_CONVERSION_VALUE_ARITY,
    BOZ_FIXED_RESULT_WIDTH,
    KEYWORD_DUMMY_ORDER,
    KIND_SELECTOR_VALUE_ARITY,
    MASK_KIND_INTRINSICS,
    OPERAND_KIND_INTRINSICS,
    ORDERED_ARGUMENT_INTRINSICS,
    TYPE_ONLY_INQUIRY_INTRINSICS,
    VALUE_KIND_INTRINSICS,
    complex_ctor_for_kind,
    conversion_cast_width,
    runtime_name,
    type_directed_runtime_name,
)
from src.lowering.bound_context import OptionalBindings
from src.lowering.bound_array import (
    const_array_to_cpp,
    explicit_kind_width,
    lower_array_constructor,
    lower_array_or_elemental_call,
    lower_array_ref_or_call,
    lower_implied_do,
    project_bit_value_kind,
    type_expr_to_cpp,
)
from src.type_mapping import literal_to_cpp

_BINARY_OP_MAP: dict[str, str] = {
    "+": " + ",
    "-": " - ",
    "*": " * ",
    "/": " / ",
    ".AND.": " && ",
    ".OR.": " || ",
    "==": " == ",
    ".EQ.": " == ",
    "/=": " != ",
    ".NE.": " != ",
    "<": " < ",
    ".LT.": " < ",
    "<=": " <= ",
    ".LE.": " <= ",
    ">": " > ",
    ".GT.": " > ",
    ">=": " >= ",
    ".GE.": " >= ",
}

_UNARY_OP_MAP: dict[str, str] = {
    "+": "+",
    "-": "-",
    ".NOT.": "!",
}

# Elemental math intrinsics whose executable call is kept as a runtime call
# even when the argument is constant: folding ``SQRT(4.0)`` to ``2.0f`` hides
# the type-directed helper (real ``std::sqrt`` vs complex ``f2c::csqrt``).
_EXECUTABLE_MATH_INTRINSICS: frozenset[str] = frozenset({
    "SQRT", "EXP", "LOG", "LOG10", "SIN", "COS", "TAN", "ASIN", "ACOS", "ATAN",
    "ATAN2", "SINH", "COSH", "TANH",
})


def _format_real_value(raw: object, kind_width: int) -> str:
    text = str(raw).replace("d", "e").replace("D", "E")
    if "." not in text and "e" not in text.lower():
        text = f"{text}.0"
    if kind_width <= 4 and not text.lower().endswith("f"):
        return f"{text}f"
    return text


def _explicit_kind_width(type_expr: TypeExpr | None) -> int | None:
    return explicit_kind_width(type_expr)


def _type_key_from_expr_type(
    type_expr: TypeExpr | None,
    int_width: int,
    real_width: int,
) -> str | None:
    if not isinstance(type_expr, IntrinsicTypeExpr):
        return None
    kw = _explicit_kind_width(type_expr)
    if type_expr.category is IntrinsicCategory.INTEGER:
        return "int"
    if type_expr.category is IntrinsicCategory.REAL:
        w = max(4, kw) if kw is not None else real_width
        return default_real_type_name(w)
    if type_expr.category is IntrinsicCategory.COMPLEX:
        w = max(4, kw) if kw is not None else real_width
        return complex_ctor_name(w)
    if type_expr.category is IntrinsicCategory.CHARACTER:
        return "char"
    _ = int_width
    return None


def _integer_operand_width(
    type_exprs: Sequence[TypeExpr | None],
    int_width: int,
) -> int:
    best: int | None = None
    for texpr in type_exprs:
        if isinstance(texpr, IntrinsicTypeExpr) and texpr.category is IntrinsicCategory.INTEGER:
            kw = _explicit_kind_width(texpr) or int_width
            if best is None or kw > best:
                best = kw
    return best if best is not None else int_width


_STR_REL_SUFFIX: dict[str, str] = {
    "==": "eq",
    ".EQ.": "eq",
    "/=": "ne",
    ".NE.": "ne",
    "<": "lt",
    ".LT.": "lt",
    "<=": "le",
    ".LE.": "le",
    ">": "gt",
    ".GT.": "gt",
    ">=": "ge",
    ".GE.": "ge",
}


def _is_unpadded_cpp_str_expr(expr: CppExpression | None) -> bool:
    if expr is None:
        return False
    if isinstance(expr, CppStringLiteral):
        return True
    if isinstance(expr, CppParenExpr):
        return _is_unpadded_cpp_str_expr(expr.inner)
    if isinstance(expr, CppBinaryOp) and expr.op == " + ":
        return True
    if isinstance(expr, CppFunctionCall):
        return expr.name.endswith(("::trim", "::repeat", "::char_", "::achar", "char_", "achar"))
    return False


def lower_hollerith_expr(
    raw_val: object,
    target_cpp_type: str | None = None,
) -> CppExpression:
    """Lower a Hollerith literal value to a string literal or ``f2c::hollerith<T>``."""
    from src.type_mapping import hollerith_chars, hollerith_type_name

    s = str(raw_val)
    chars = hollerith_chars(s)
    if chars is None:
        chars = s
    cpp_str = literal_to_cpp("CHARACTER", "'" + chars.replace("'", "''") + "'")
    if cpp_str is None:
        cpp_str = '""'
    if target_cpp_type:
        return CppFunctionCall(
            name=hollerith_type_name(target_cpp_type),
            args=[CppStringLiteral(value=cpp_str)],
            is_intrinsic=True,
        )
    return CppStringLiteral(value=cpp_str)


def _lower_literal_node(
    raw_value: object,
    lit_type: str,
    kw: int | None,
    real_width: int,
) -> CppExpression:
    if lit_type == "HOLLERITH":
        return lower_hollerith_expr(raw_value, None)
    if lit_type == "LOGICAL":
        val = "true" if bool(raw_value) else "false"
        if kw is not None and kw != 4:
            return CppLiteral(
                value=f"{default_logical_type_name(kw)}({val})",
                lit_type="LOGICAL",
                explicit_type=True,
            )
        return CppLiteral(value=val, lit_type="LOGICAL")

    if lit_type in ("DOUBLE", "DOUBLE PRECISION"):
        width = kw if kw is not None else 8
        return CppLiteral(value=_format_real_value(raw_value, width), lit_type="DOUBLE")

    if lit_type in ("CHARACTER", "STRING"):
        from src.type_mapping import character_literal_payload

        cpp_value = literal_to_cpp("CHARACTER", raw_value)
        if cpp_value is None:
            raise ValueError(f"cannot lower CHARACTER literal value {raw_value!r}")
        payload = character_literal_payload(raw_value)
        if payload is None:
            payload = str(raw_value)
        if "\x00" in payload:
            return CppFunctionCall(
                name="std::string",
                args=[CppStringLiteral(value=cpp_value), CppLiteral(value=str(len(payload.encode("utf-8"))))],
                is_intrinsic=True,
            )
        return CppStringLiteral(value=cpp_value)

    if lit_type == "REAL":
        width = kw if kw is not None else real_width
        return CppLiteral(value=_format_real_value(raw_value, width), lit_type="REAL")

    if kw is not None:
        return CppLiteral(
            value=f"{default_int_type_name(kw)}({raw_value})",
            lit_type="INTEGER",
            explicit_type=True,
        )
    if isinstance(raw_value, int) and not isinstance(raw_value, bool) and (raw_value > 0x7FFFFFFF or raw_value < -0x80000000):
        if raw_value <= 0x7FFFFFFFFFFFFFFF:
            return CppLiteral(
                value=f"{default_int_type_name(8)}({raw_value}LL)",
                lit_type="INTEGER",
                explicit_type=True,
            )
        return CppStaticCast(
            target_type=default_int_type_name(8),
            inner=CppLiteral(value=f"{raw_value}ULL", lit_type="INTEGER", explicit_type=True),
        )
    return CppLiteral(value=str(raw_value), lit_type="INTEGER")


def lower_scalar_const_value(
    val: ScalarConstValue,
    type_expr: TypeExpr | None,
    real_width: int,
    int_width: int = 4,
) -> CppExpression:
    """Lower a folded scalar constant into a CppExpression."""
    kw = _explicit_kind_width(type_expr)
    if isinstance(val, bool):
        return _lower_literal_node(val, "LOGICAL", kw, real_width)
    if isinstance(val, int):
        return _lower_literal_node(val, "INTEGER", kw, real_width)
    if isinstance(val, float):
        return _lower_literal_node(repr(val), "REAL", kw or real_width, real_width)
    if isinstance(val, str):
        if isinstance(type_expr, IntrinsicTypeExpr) and type_expr.category is not IntrinsicCategory.CHARACTER:
            if type_expr.category is IntrinsicCategory.INTEGER:
                tcpp = default_int_type_name(kw or int_width)
            elif type_expr.category is IntrinsicCategory.REAL:
                tcpp = default_real_type_name(kw or real_width)
            else:
                tcpp = default_logical_type_name(kw or int_width)
            return lower_hollerith_expr(val, tcpp)
        quoted = "'" + val.replace("'", "''") + "'"
        return _lower_literal_node(quoted, "CHARACTER", kw, real_width)
    w = max(4, kw) if kw is not None else real_width

    def _fmt_cx_part(x: float) -> str:
        s = repr(float(x))
        if "." not in s and "e" not in s.lower():
            s += ".0"
        return s

    return CppAggregateInit(
        type_name=complex_ctor_name(w),
        elements=[
            CppLiteral(value=_fmt_cx_part(val.real), lit_type="DOUBLE" if w >= 8 else "REAL"),
            CppLiteral(value=_fmt_cx_part(val.imag), lit_type="DOUBLE" if w >= 8 else "REAL"),
        ],
    )


def _lower_const_value(
    val: SemanticConstValue,
    type_expr: TypeExpr | None,
    int_width: int,
    real_width: int,
    *,
    for_var_decl: bool = False,
) -> CppExpression:
    if isinstance(val, ConstArrayValue):
        if type_expr is None:
            raise ValueError("folded ConstArrayValue missing resolved TypeExpr")
        return const_array_to_cpp(
            val,
            type_expr,
            int_width,
            real_width,
            lambda sv, ste, srw: lower_scalar_const_value(sv, ste, srw, int_width=int_width),
            for_var_decl=for_var_decl,
        )
    return lower_scalar_const_value(val, type_expr, real_width, int_width=int_width)


def _extract_call_actuals(syntax: SourceNode) -> list[tuple[str | None, NodeID]]:
    actuals: list[tuple[str | None, NodeID]] = []
    stack: list[object] = list(reversed(source_field(syntax, "actuals")))
    while stack:
        item = stack.pop()
        if isinstance(item, SourceActual):
            kw = (
                item.keyword.spelling.strip().lower()
                if isinstance(item.keyword, ActualKeywordToken)
                else None
            )
            val = item.value
            if hasattr(val, "expression_node") and isinstance(getattr(val, "expression_node"), NodeID):
                actuals.append((kw, getattr(val, "expression_node")))
        elif isinstance(item, SourceSequenceValue):
            stack.extend(reversed(item.items))
        elif isinstance(item, SourceChild):
            actuals.append((None, item.node_id))
    return actuals


def _bind_call_args(
    actuals: list[tuple[str | None, NodeID]],
    param_names: tuple[str, ...],
) -> dict[str, NodeID]:
    bound: dict[str, NodeID] = {}
    pos_idx = 0
    for kw, nid in actuals:
        if kw is not None:
            bound[kw] = nid
            continue
        while pos_idx < len(param_names) and param_names[pos_idx] in bound:
            pos_idx += 1
        if pos_idx < len(param_names):
            bound[param_names[pos_idx]] = nid
            pos_idx += 1
    return bound


_LAST_MPA_CID: object = None
_LAST_MPA_EIDS: frozenset[EntityID] = frozenset()
_LOCAL_MPA_ENABLED: ContextVar[bool] = ContextVar("_LOCAL_MPA_ENABLED", default=True)


def local_mod_param_array_eids(program: BoundProgram) -> frozenset[EntityID]:
    """Return module PARAMETER array EntityIDs never referenced from another file."""
    if not _LOCAL_MPA_ENABLED.get():
        return frozenset()
    global _LAST_MPA_CID, _LAST_MPA_EIDS
    if _LAST_MPA_CID == program.compilation_id:
        return _LAST_MPA_EIDS
    from src.hir.semantic_plans import ShapeSpec
    from src.hir.semantic_values import ScopeKind

    candidates: dict[EntityID, object] = {}
    for ent in program.entities:
        if ent.entity_id.scope.kind is not ScopeKind.MODULE or not ent.declarations:
            continue
        is_param = any(rc.value.parameter for decl in ent.declarations for rc in decl.role.cases)
        is_arr = any(isinstance(sc.value, ShapeSpec) for decl in ent.declarations for sc in decl.shape.cases)
        if is_param and is_arr:
            candidates[ent.entity_id] = ent.entity_id.scope.owner_node.origin.file_id
    if candidates:
        for rid, ref in program.references:
            r_file = rid.node_id.origin.file_id
            for tc in ref.targets.cases:
                owner_file = candidates.get(tc.value)
                if owner_file is not None and r_file != owner_file:
                    candidates.pop(tc.value, None)
    result = frozenset(candidates.keys())
    _LAST_MPA_CID = program.compilation_id
    _LAST_MPA_EIDS = result
    return result


def _guarded_int_widths(
    program: BoundProgram,
    node_id: NodeID,
    int_width: int,
    arena: GuardArena,
    depth: int = 0,
) -> list[tuple[GuardID, int | None]]:
    """Collect active (guard, int_kind_width) pairs, recovering multi-arm ReferenceID types."""
    bnode = program.node(node_id)
    if depth < 4:
        sn = bnode.syntax.source
        st = sn.node_id.structural_path
        tag = str(st[1]) if len(st) > 1 else ""
        if tag == "UnaryOp":
            op = source_scalar_str(sn, "op").strip().upper()
            ch = source_single_field(sn, "operand")
            if op in ("+", "-") and isinstance(ch, SourceChild):
                return _guarded_int_widths(program, ch.node_id, int_width, arena, depth + 1)
        elif tag == "BinaryOp":
            op = source_scalar_str(sn, "op").strip().upper()
            lc = source_single_field(sn, "left")
            rc = source_single_field(sn, "right")
            if op in ("+", "-", "*", "/") and isinstance(lc, SourceChild) and isinstance(rc, SourceChild):
                lw = _guarded_int_widths(program, lc.node_id, int_width, arena, depth + 1)
                rw = _guarded_int_widths(program, rc.node_id, int_width, arena, depth + 1)
                if len(lw) > 1 or len(rw) > 1:
                    combined: list[tuple[GuardID, int | None]] = []
                    for g1, w1 in lw:
                        for g2, w2 in rw:
                            ag = arena.and_(g1, g2)
                            if arena.satisfiable(ag) is Proof.NO:
                                continue
                            w = max(w1, w2) if (w1 is not None and w2 is not None) else None
                            combined.append((ag, w))
                    if combined:
                        return combined

    gv = program.expr_guarded_type(node_id)
    cases = [c for c in gv.cases if arena.satisfiable(c.guard) is not Proof.NO] if gv is not None else []
    if isinstance(bnode.records, tuple):
        for rec_id in bnode.records:
            if isinstance(rec_id, ReferenceID):
                ref_gv = program.reference(rec_id).value_type
                ref_live = [c for c in ref_gv.cases if arena.satisfiable(c.guard) is not Proof.NO]
                if len(ref_live) > len(cases):
                    cases = ref_live
                break
    return [
        (
            c.guard,
            (explicit_kind_width(c.value) or int_width)
            if isinstance(c.value, IntrinsicTypeExpr) and c.value.category is IntrinsicCategory.INTEGER
            else None,
        )
        for c in cases
    ]


def _maybe_narrow_int_result(
    program: BoundProgram,
    node_id: NodeID,
    expr: CppExpression,
    int_width: int,
    arena: GuardArena,
) -> CppExpression:
    """Narrow integer unary/binary op results when active cases have width 1 or 2."""
    gv = program.expr_guarded_type(node_id)
    if gv is None or not gv.cases:
        return expr
    cases = _guarded_int_widths(program, node_id, int_width, arena)
    if not cases:
        return expr
    kws = [kw for _, kw in cases]
    if not any(kw in (1, 2) for kw in kws):
        return expr
    if len(set(kws)) == 1:
        kw0 = kws[0]
        assert kw0 is not None
        return CppStaticCast(target_type=default_int_type_name(kw0), inner=expr)
    from src.cpp_ir.expressions import CppIifeExpr
    from src.cpp_ir.nodes import CppReturn, CppStatement
    from src.lowering.bound_guards import guarded_statements

    arms: list[tuple[GuardID, list[CppStatement]]] = [
        (
            g,
            [
                CppReturn(
                    value_expr=(
                        CppStaticCast(target_type=default_int_type_name(kw), inner=expr)
                        if kw in (1, 2)
                        else expr
                    )
                )
            ],
        )
        for g, kw in cases
    ]
    return CppIifeExpr(stmts=guarded_statements(program, arena, gv.domain, arms))


def lower_bound_expr(
    program: BoundProgram,
    node_id: NodeID,
    int_width: int,
    real_width: int,
    local_vars: Mapping[str, str] | None = None,
    *,
    is_lhs: bool = False,
    in_io_list: bool = False,
    is_read_io: bool = False,
    logical_io_tag: str = "",
    optional_bindings: OptionalBindings | None = None,
    non_ptr_shadows: frozenset[str] = frozenset(),
    _actuals_override: tuple[tuple[str | None, NodeID], ...] | None = None,
    _result_type_override: IntrinsicTypeExpr | None = None,
    _result_rank_override: int | None = None,
    _argument_type_overrides: Mapping[NodeID, IntrinsicTypeExpr] | None = None,
    _argument_rank_overrides: Mapping[NodeID, int] | None = None,
    arena: GuardArena | None = None,
) -> CppExpression:
    """Lower a sealed BoundNode expression/designator into a CppExpression."""
    def _get_arena() -> GuardArena:
        nonlocal arena
        if arena is None:
            arena = program.guard_arena()
        return arena

    bound_node = program.node(node_id)
    syntax = bound_node.syntax.source
    st = syntax.node_id.structural_path
    tag = str(st[1]) if len(st) > 1 else ""

    if tag in ("ArrayRef", "SubstringRef"):
        return lower_array_ref_or_call(
            program,
            node_id,
            syntax,
            tag,
            int_width,
            real_width,
            lambda p, nid, iw, rw, lv: lower_bound_expr(
                p, nid, iw, rw, lv, optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows
            ),
            lower_scalar_const_value,
            local_vars,
            is_lhs=is_lhs,
        )

    if tag == "ArrayConstructor":
        et_gv_ac = program.expr_guarded_type(node_id)
        if et_gv_ac is not None and len(et_gv_ac.cases) > 1:
            arena_ac = _get_arena()
            live_ac = [c for c in et_gv_ac.cases if arena_ac.satisfiable(c.guard) is not Proof.NO]
            if len(live_ac) > 1:
                from src.cpp_ir.expressions import CppIifeExpr
                from src.cpp_ir.nodes import CppReturn
                from src.lowering.bound_guards import guarded_statements

                arm_ac_exprs = [
                    lower_array_constructor(
                        program,
                        node_id,
                        syntax,
                        int_width,
                        real_width,
                        lambda p, nid, iw, rw, lv: lower_bound_expr(
                            p, nid, iw, rw, lv, optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows
                        ),
                        local_vars,
                        elem_type_override=c.value,
                    )
                    for c in live_ac
                ]
                if any(ae != arm_ac_exprs[0] for ae in arm_ac_exprs[1:]):
                    body_ac = guarded_statements(
                        program,
                        arena_ac,
                        et_gv_ac.domain,
                        [(c.guard, [CppReturn(value_expr=ae)]) for c, ae in zip(live_ac, arm_ac_exprs)],
                    )
                    return CppIifeExpr(stmts=body_ac)
                return arm_ac_exprs[0]
        return lower_array_constructor(
            program,
            node_id,
            syntax,
            int_width,
            real_width,
            lambda p, nid, iw, rw, lv: lower_bound_expr(
                p, nid, iw, rw, lv, optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows
            ),
            local_vars,
        )

    if tag == "ImpliedDo":
        return lower_implied_do(
            program,
            node_id,
            syntax,
            int_width,
            real_width,
            lambda p, nid, iw, rw, lv: lower_bound_expr(
                p,
                nid,
                iw,
                rw,
                lv,
                in_io_list=in_io_list,
                is_read_io=is_read_io,
                logical_io_tag=logical_io_tag,
                optional_bindings=optional_bindings,
                non_ptr_shadows=non_ptr_shadows,
            ),
            local_vars,
            in_io_list=in_io_list,
            is_read_io=is_read_io,
            logical_io_tag=logical_io_tag,
        )

    if tag == "Identifier":
        raw_name = source_scalar_str(syntax, "name") or source_scalar_str(syntax, "base_name")
        low_ident = raw_name.strip().lower()
        if local_vars is not None and low_ident in local_vars:
            return CppVariableRef(name=raw_name, safe_name=local_vars[low_ident])
        ref_id = next(
            (rec for rec in bound_node.records if isinstance(rec, ReferenceID)),
            None,
        ) if isinstance(bound_node.records, tuple) else None
        if ref_id is None:
            raise ValueError(f"identifier node missing ReferenceID: {node_id}")
        bref = program.reference(ref_id)
        _arena_id = _get_arena()
        effective_guard = bound_node.source_guard
        if program.invalid_subdomains:
            inv_g = program.invalid_guard_for_node(node_id, _arena_id)
            if _arena_id.satisfiable(inv_g) is not Proof.NO:
                effective_guard = _arena_id.and_(effective_guard, _arena_id.not_(inv_g))
        def _lower_id_target(target_eid: EntityID, target_guard: GuardID) -> CppExpression:
            from src.lowering.bound_array import cray_pointee_view_expr
            cray_expr = cray_pointee_view_expr(program, target_eid, int_width, real_width)
            if cray_expr is not None:
                return cray_expr
            np = program.name_for(target_eid, target_guard, _arena_id)
            if target_eid.kind is EntityKind.SYNTHETIC or any(
                role.value.parameter
                for decl in program.entity(target_eid).declarations
                for role in decl.role.cases
            ):
                cv = program.constant_value(target_eid)
                if (
                    cv is not None
                    and cv.cases
                    and all(not isinstance(c.value, ConstArrayValue) for c in cv.cases)
                    and (target_eid.kind is EntityKind.SYNTHETIC or bool(np.module_name))
                ):
                    def _const_lit(cval: object) -> CppExpression | None:
                        if isinstance(cval, bool):
                            return CppLiteral(value="true" if cval else "false", lit_type="LOGICAL")
                        if isinstance(cval, int):
                            return CppLiteral(value=str(cval), lit_type="INTEGER")
                        if isinstance(cval, float):
                            return CppLiteral(value=repr(cval), lit_type="REAL")
                        if isinstance(cval, str):
                            return CppStringLiteral(value=literal_to_cpp("CHARACTER", cval) or '""')
                        if isinstance(cval, complex):
                            return lower_scalar_const_value(
                                cval, expr_type_in_domain(program, node_id), real_width, int_width=int_width
                            )
                        return None

                    if len(cv.cases) == 1:
                        lit = _const_lit(guarded_case_value(cv))
                        if lit is not None:
                            return lit
                    else:
                        from src.cpp_ir.expressions import CppIifeExpr
                        from src.cpp_ir.nodes import CppReturn, CppStatement
                        from src.lowering.bound_guards import guarded_statements

                        param_branches: list[tuple[GuardID, list[CppStatement]]] = []
                        for ccase in cv.cases:
                            active = _arena_id.and_(target_guard, ccase.guard)
                            if _arena_id.satisfiable(active) is Proof.NO:
                                continue
                            lit = _const_lit(ccase.value)
                            if lit is not None:
                                param_branches.append((active, [CppReturn(value_expr=lit)]))
                        if param_branches:
                            return CppIifeExpr(
                                stmts=guarded_statements(
                                    program, _arena_id, target_guard, param_branches
                                )
                            )
            safe_name = np.emitted_name
            expr_raw_name = raw_name or safe_name
            is_local_mpa = bool(np.module_name) and target_eid in local_mod_param_array_eids(program)
            if np.module_name and not is_local_mpa:
                from src.lowering.bound_stmt import module_var_ref_expr

                return module_var_ref_expr(program, target_eid, np)
            return CppVariableRef(
                name=safe_name if is_local_mpa else expr_raw_name,
                safe_name=safe_name,
                module_name="" if is_local_mpa else np.module_name,
            )

        active_exprs: list[tuple[GuardID, CppExpression]] = []
        for tc in bref.targets.cases:
            active_g = _arena_id.and_(effective_guard, tc.guard)
            if _arena_id.satisfiable(active_g) is Proof.NO:
                continue
            active_exprs.append((active_g, _lower_id_target(tc.value, active_g)))
        if not active_exprs:
            raise ValueError(f"identifier reference has no active target under {effective_guard}: {node_id}")
        if len(active_exprs) == 1 or len({e.render() for _g, e in active_exprs}) == 1:
            return active_exprs[0][1]
        from src.cpp_ir.cpp_types import CppNamedType
        from src.cpp_ir.expressions import CppIifeExpr
        from src.cpp_ir.nodes import CppReturn
        from src.lowering.bound_guards import guarded_statements

        return CppIifeExpr(
            stmts=guarded_statements(
                program,
                _arena_id,
                effective_guard,
                [(g, [CppReturn(value_expr=e)]) for g, e in active_exprs],
            ),
            return_type=CppNamedType(name="decltype(auto)") if is_lhs else None,
        )

    if tag == "Literal":
        lit_type = source_scalar_str(syntax, "lit_type").strip().upper()
        def _lower_lit_with_type(solved_t: TypeExpr | None) -> CppExpression:
            kw = _explicit_kind_width(solved_t)
            if lit_type in ("COMPLEX", "DOUBLE_COMPLEX"):
                comp_nodes = [
                    it.node_id for it in source_field(syntax, "value") if isinstance(it, SourceChild)
                ]
                assert len(comp_nodes) == 2
                r_expr = lower_bound_expr(program, comp_nodes[0], int_width, real_width, local_vars, optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows)
                i_expr = lower_bound_expr(program, comp_nodes[1], int_width, real_width, local_vars, optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows)
                w = kw if kw is not None else (8 if lit_type == "DOUBLE_COMPLEX" else real_width)
                return CppFunctionCall(
                    name=complex_ctor_for_kind(w),
                    args=[r_expr, i_expr],
                    is_intrinsic=True,
                )
            if kw is None:
                kind_syn = source_single_field(syntax, "kind_syntax")
                if (
                    isinstance(kind_syn, SourceLiteralKindSyntax)
                    and kind_syn.form is SourceLiteralKindForm.NUMERIC
                    and kind_syn.site is SourceLiteralKindSite.SUFFIX
                ):
                    kw = int(kind_syn.spelling[1:])
            val_item = source_single_field(syntax, "value")
            raw_val = val_item.value if isinstance(val_item, SourceScalarValue) else 0
            return _lower_literal_node(raw_val, lit_type, kw, real_width)

        et_gv_lit = program.expr_guarded_type(node_id)
        expr: CppExpression
        if et_gv_lit is not None and len(et_gv_lit.cases) > 1:
            arena_lit = _get_arena()
            live_lit = [c for c in et_gv_lit.cases if arena_lit.satisfiable(c.guard) is not Proof.NO]
            if len(live_lit) > 1:
                arm_lit_exprs = [_lower_lit_with_type(c.value) for c in live_lit]
                if any(le != arm_lit_exprs[0] for le in arm_lit_exprs[1:]):
                    from src.cpp_ir.expressions import CppIifeExpr
                    from src.cpp_ir.nodes import CppReturn
                    from src.lowering.bound_guards import guarded_statements

                    body_lit = guarded_statements(
                        program,
                        arena_lit,
                        et_gv_lit.domain,
                        [(c.guard, [CppReturn(value_expr=le)]) for c, le in zip(live_lit, arm_lit_exprs)],
                    )
                    expr = CppIifeExpr(stmts=body_lit)
                else:
                    expr = arm_lit_exprs[0]
            else:
                expr = _lower_lit_with_type(live_lit[0].value if live_lit else expr_type_in_domain(program, node_id))
        else:
            expr = _lower_lit_with_type(expr_type_in_domain(program, node_id))
        if source_scalar_bool(syntax, "parenthesized", False):
            return CppParenExpr(inner=expr)
        return expr

    if tag == "UnaryOp":
        call_plan = program.call_plan_for_node(node_id)
        if call_plan is not None:
            from src.lowering.bound_call import lower_bound_user_func_call
            return lower_bound_user_func_call(
                program, _get_arena(), node_id, call_plan,
                int_width, real_width, local_vars, optional_bindings, non_ptr_shadows=non_ptr_shadows)
        op = source_scalar_str(syntax, "op").strip().upper()
        cpp_op = _UNARY_OP_MAP[op]
        op_child = source_single_field(syntax, "operand")
        assert isinstance(op_child, SourceChild)
        inner = lower_bound_expr(program, op_child.node_id, int_width, real_width, local_vars, optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows)
        if op == "+" and expr_rank_in_domain(program, op_child.node_id) > 0:
            return CppParenExpr(inner=inner) if source_scalar_bool(syntax, "parenthesized", False) else inner
        res: CppExpression
        folded_narrowed = False
        if op == "-" and expr_rank_in_domain(program, node_id) == 0:
            if isinstance(inner, CppLiteral) and inner.lit_type == "INTEGER" and inner.value.isdigit() and int(inner.value) <= 2147483647:
                res = CppLiteral(value=f"-{inner.value}", lit_type="INTEGER")
            elif (
                isinstance(inner, CppLiteral)
                and inner.lit_type == "INTEGER"
                and inner.explicit_type
            ):
                for fn, limit in (("f2c_i1", 127), ("f2c_i2", 32767), ("f2c_i4", 2147483647)):
                    prefix = f"{fn}("
                    if inner.value.startswith(prefix) and inner.value.endswith(")"):
                        arg_s = inner.value[len(prefix):-1]
                        if arg_s.isdigit() and int(arg_s) <= limit:
                            res = CppLiteral(
                                value=f"{fn}(-{arg_s})",
                                lit_type="INTEGER",
                                explicit_type=True,
                            )
                            folded_narrowed = True
                        break
                if not folded_narrowed:
                    res = CppUnaryOp(op=cpp_op, operand=inner)
            else:
                res = CppUnaryOp(op=cpp_op, operand=inner)
        else:
            res = CppUnaryOp(op=cpp_op, operand=inner)
        if op in ("+", "-") and not folded_narrowed and expr_rank_in_domain(program, node_id) == 0:
            res = _maybe_narrow_int_result(program, node_id, res, int_width, _get_arena())
        if source_scalar_bool(syntax, "parenthesized", False):
            return CppParenExpr(inner=res)
        return res

    if tag == "BinaryOp":
        call_plan = program.call_plan_for_node(node_id)
        if call_plan is not None:
            from src.lowering.bound_call import lower_bound_user_func_call
            return lower_bound_user_func_call(
                program, _get_arena(), node_id, call_plan,
                int_width, real_width, local_vars, optional_bindings, non_ptr_shadows=non_ptr_shadows)
        op = source_scalar_str(syntax, "op").strip().upper()
        lc = source_single_field(syntax, "left")
        rc = source_single_field(syntax, "right")
        assert isinstance(lc, SourceChild) and isinstance(rc, SourceChild)
        left = lower_bound_expr(program, lc.node_id, int_width, real_width, local_vars, optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows)
        right = lower_bound_expr(program, rc.node_id, int_width, real_width, local_vars, optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows)
        res_b: CppExpression
        if op == "//":
            if expr_rank_in_domain(program, node_id) > 0:
                from src.abi.names import concat_arrays_fn_name
                from src.lowering.bound_array import _materialize_section_if_needed
                l_cat = _materialize_section_if_needed(
                    program, lc.node_id, left, expr_rank_in_domain(program, lc.node_id)
                )
                r_cat = _materialize_section_if_needed(
                    program, rc.node_id, right, expr_rank_in_domain(program, rc.node_id)
                )
                res_b = CppFunctionCall(
                    name=concat_arrays_fn_name(),
                    args=[l_cat, r_cat],
                    is_intrinsic=True,
                )
            else:
                folded = constant_fold_string_concat(left, right, "//")
                if folded is not None:
                    res_b = folded
                else:
                    def _is_single_char_expr(nid_c: NodeID, e_c: CppExpression) -> bool:
                        if isinstance(e_c, CppStaticCast) and e_c.target_type == "char":
                            return True
                        csyn = program.node(nid_c).syntax.source
                        csp = csyn.node_id.structural_path
                        if len(csp) > 1 and str(csp[1]) == "FunctionCall":
                            cname_c = (source_scalar_str(csyn, "name") or source_scalar_str(csyn, "base_name")).strip().upper()
                            if cname_c in ("CHAR", "ACHAR"):
                                return True
                        return False

                    if _is_single_char_expr(lc.node_id, left):
                        left = CppFunctionCall(name=char_value_fn_name(), args=[left], is_intrinsic=True)
                    if _is_single_char_expr(rc.node_id, right):
                        right = CppFunctionCall(name=char_value_fn_name(), args=[right], is_intrinsic=True)
                    res_b = CppBinaryOp(left=left, op=" + ", right=right)
        elif op == "**":
            res_b = CppFunctionCall(
                name=runtime_name("pow"),
                args=[left, right],
                is_intrinsic=True,
            )
        elif op in (".EQV.", ".NEQV."):
            if expr_rank_in_domain(program, node_id) > 0:
                eqv_op = " == " if op == ".EQV." else " != "
                res_b = CppBinaryOp(left=left, op=eqv_op, right=right)
            else:
                bool_op = " == " if op == ".EQV." else " != "
                lhs_b = CppFunctionCall(name="bool", args=[left], is_intrinsic=True)
                rhs_b = CppFunctionCall(name="bool", args=[right], is_intrinsic=True)
                res_b = CppBinaryOp(left=lhs_b, op=bool_op, right=rhs_b)
        else:
            if op in ("==", "/=", ".EQ.", ".NE."):
                lt_b = expr_type_in_domain(program, lc.node_id)
                rt_b = expr_type_in_domain(program, rc.node_id)
                lsyn = program.node(lc.node_id).syntax.source
                rsyn = program.node(rc.node_id).syntax.source
                l_lit_t = source_scalar_str(lsyn, "lit_type").strip().upper() if len(lsyn.node_id.structural_path) > 1 and str(lsyn.node_id.structural_path[1]) == "Literal" else ""
                r_lit_t = source_scalar_str(rsyn, "lit_type").strip().upper() if len(rsyn.node_id.structural_path) > 1 and str(rsyn.node_id.structural_path[1]) == "Literal" else ""
                l_is_h = l_lit_t in ("HOLLERITH", "CHARACTER", "STRING")
                r_is_h = r_lit_t in ("HOLLERITH", "CHARACTER", "STRING")

                def _hollerith_payload(syn_n: SourceNode, lit_t: str) -> str:
                    raw_hv = source_single_field(syn_n, "value")
                    raw_hs = raw_hv.value if isinstance(raw_hv, SourceScalarValue) and isinstance(raw_hv.value, str) else ""
                    if lit_t != "HOLLERITH" and len(raw_hs) >= 2 and raw_hs[0] == raw_hs[-1] and raw_hs[0] in ("'", '"'):
                        raw_hs = raw_hs[1:-1].replace(raw_hs[0] * 2, raw_hs[0])
                    return raw_hs

                if r_is_h and isinstance(lt_b, IntrinsicTypeExpr) and lt_b.category in (
                    IntrinsicCategory.INTEGER, IntrinsicCategory.REAL, IntrinsicCategory.LOGICAL
                ):
                    from src.cpp_ir.emitter import emit_type
                    tcpp = emit_type(type_expr_to_cpp(lt_b, int_width, real_width, program=program))
                    right = lower_hollerith_expr(_hollerith_payload(rsyn, r_lit_t), tcpp)
                elif l_is_h and isinstance(rt_b, IntrinsicTypeExpr) and rt_b.category in (
                    IntrinsicCategory.INTEGER, IntrinsicCategory.REAL, IntrinsicCategory.LOGICAL
                ):
                    from src.cpp_ir.emitter import emit_type
                    tcpp = emit_type(type_expr_to_cpp(rt_b, int_width, real_width, program=program))
                    left = lower_hollerith_expr(_hollerith_payload(lsyn, l_lit_t), tcpp)
            else:
                lt_b = expr_type_in_domain(program, lc.node_id)
                rt_b = expr_type_in_domain(program, rc.node_id)
            rel_suf = _STR_REL_SUFFIX.get(op)
            if (
                rel_suf is not None
                and expr_rank_in_domain(program, node_id) == 0
                and isinstance(lt_b, IntrinsicTypeExpr)
                and lt_b.category is IntrinsicCategory.CHARACTER
                and isinstance(rt_b, IntrinsicTypeExpr)
                and rt_b.category is IntrinsicCategory.CHARACTER
            ):
                def _single_char_substr(e: CppExpression) -> CppExpression | None:
                    if (
                        isinstance(e, CppSubstringRef)
                        and not e.is_char_array
                        and not e.address_mode
                        and e.step is None
                        and e.lo is not None
                        and e.hi is not None
                        and not e.single_char
                        and e.lo.render() == e.hi.render()
                    ):
                        return _dc_replace(e, single_char=True)
                    return None

                def _as_char_lit(e: CppExpression) -> CppExpression | None:
                    if not isinstance(e, CppStringLiteral):
                        return None
                    interior = e.interior()
                    if len(interior) == 1 and interior != "\\":
                        body = "\\'" if interior == "'" else interior
                        return CppLiteral(value=f"'{body}'", lit_type="CHARACTER")
                    if interior in ("\\\\", "\\'", '\\"', "\\n", "\\t", "\\r", "\\0"):
                        return CppLiteral(value=f"'{interior}'", lit_type="CHARACTER")
                    return None

                lsc = _single_char_substr(left)
                rsc = _single_char_substr(right)
                lcl = _as_char_lit(left)
                rcl = _as_char_lit(right)
                if lsc is not None and rsc is not None:
                    res_b = CppBinaryOp(left=lsc, op=_BINARY_OP_MAP[op], right=rsc)
                elif lsc is not None and rcl is not None:
                    res_b = CppBinaryOp(left=lsc, op=_BINARY_OP_MAP[op], right=rcl)
                elif lcl is not None and rsc is not None:
                    res_b = CppBinaryOp(left=lcl, op=_BINARY_OP_MAP[op], right=rsc)
                elif _is_unpadded_cpp_str_expr(left) and _is_unpadded_cpp_str_expr(right):
                    res_b = CppFunctionCall(
                        name=runtime_name(f"STR_REL_{rel_suf.upper()}"),
                        args=[left, right],
                        is_intrinsic=True,
                    )
                else:
                    res_b = CppBinaryOp(left=left, op=_BINARY_OP_MAP[op], right=right)
            else:
                if (
                    op in (".AND.", ".OR.")
                    and expr_rank_in_domain(program, node_id) == 0
                    and program.fortran_compiler != "ifort"
                ):
                    _BOOL_CALL_NAMES = frozenset({
                        "bool",
                        "present_",
                        *(
                            runtime_name(k)
                            for k in (
                                "ALLOCATED",
                                "ASSOCIATED",
                                "PRESENT",
                                "ANY",
                                "ALL",
                                "ISNAN",
                                "IS_CONTIGUOUS",
                                "SAME_TYPE_AS",
                                "EXTENDS_TYPE_OF",
                                "STR_REL_EQ",
                                "STR_REL_NE",
                                "STR_REL_LT",
                                "STR_REL_LE",
                                "STR_REL_GT",
                                "STR_REL_GE",
                            )
                        ),
                    })

                    def _is_cpp_bool_expr(e: CppExpression) -> bool:
                        cur: CppExpression | None = e
                        while isinstance(cur, CppParenExpr):
                            cur = cur.inner
                        if cur is None:
                            return False
                        if isinstance(cur, CppLiteral):
                            return cur.value in ("true", "false")
                        if isinstance(cur, CppBinaryOp):
                            return cur.op.strip() in ("==", "!=", "<", "<=", ">", ">=", "&&", "||")
                        if isinstance(cur, CppUnaryOp):
                            return cur.op.strip() == "!"
                        if isinstance(cur, CppStaticCast):
                            return cur.target_type == "bool"
                        if isinstance(cur, CppFunctionCall):
                            return cur.name in _BOOL_CALL_NAMES
                        return False

                    def _as_bool_sc(e: CppExpression) -> CppExpression:
                        if _is_cpp_bool_expr(e):
                            cur = e
                            while isinstance(cur, CppParenExpr):
                                inner_e = cur.inner
                                if inner_e is None:
                                    break
                                if isinstance(inner_e, CppLiteral) and inner_e.value in ("true", "false"):
                                    cur = inner_e
                                elif isinstance(inner_e, CppUnaryOp) and inner_e.op.strip() == "!":
                                    cur = inner_e
                                elif isinstance(inner_e, CppBinaryOp) and inner_e.op.strip() in ("==", "!=", "<", "<=", ">", ">="):
                                    cur = inner_e
                                else:
                                    break
                            return cur
                        return CppStaticCast(target_type="bool", inner=e)
                    left = _as_bool_sc(left)
                    right = _as_bool_sc(right)
                res_b = CppBinaryOp(left=left, op=_BINARY_OP_MAP[op], right=right)
        if op in ("+", "-", "*", "/") and expr_rank_in_domain(program, node_id) == 0:
            res_b = _maybe_narrow_int_result(program, node_id, res_b, int_width, _get_arena())
        if source_scalar_bool(syntax, "parenthesized", False):
            return CppParenExpr(inner=res_b)
        return res_b

    if tag in ("MemberAccess", "MemberArrayRef"):
        call_plan = program.call_plan_for_node(node_id)
        if call_plan is not None:
            from src.lowering.bound_call import lower_bound_user_func_call
            return lower_bound_user_func_call(
                program, _get_arena(), node_id, call_plan,
                int_width, real_width, local_vars, optional_bindings, non_ptr_shadows=non_ptr_shadows)
        tgt_f = source_single_field(syntax, "target")
        assert isinstance(tgt_f, SourceChild)
        tgt_expr = lower_bound_expr(
            program,
            tgt_f.node_id,
            int_width,
            real_width,
            local_vars,
            is_lhs=is_lhs,
            optional_bindings=optional_bindings,
            non_ptr_shadows=non_ptr_shadows,
        )
        tgt_type = expr_type_in_domain(program, tgt_f.node_id)
        tgt_rank = expr_rank_in_domain(program, tgt_f.node_id)
        member_name = source_scalar_str(syntax, "member").strip().lower()
        if isinstance(tgt_type, IntrinsicTypeExpr):
            if member_name == "kind":
                kw = _explicit_kind_width(tgt_type)
                if kw is None:
                    if tgt_type.category in (IntrinsicCategory.REAL, IntrinsicCategory.COMPLEX):
                        kw = real_width
                    elif tgt_type.category is IntrinsicCategory.CHARACTER:
                        kw = 1
                    else:
                        kw = int_width
                return CppLiteral(value=str(kw), lit_type="INTEGER")
            if member_name == "len":
                return CppStaticCast(
                    target_type="int",
                    inner=CppFunctionCall(
                        name=runtime_name("LEN", int_width, real_width),
                        args=[tgt_expr],
                        is_intrinsic=True,
                    ),
                )
            if member_name in ("re", "im") and tgt_type.category is IntrinsicCategory.COMPLEX:
                rw = _explicit_kind_width(tgt_type) or real_width
                real_t = default_real_type_name(rw)
                idx_slot = 0 if member_name == "re" else 1
                if tgt_rank > 0:
                    acc = (
                        f"[&](auto& _e) -> decltype(auto) {{ return reinterpret_cast<std::conditional_t<"
                        f"std::is_const_v<std::remove_reference_t<decltype(_e)>>, const {real_t}*, {real_t}*>>"
                        f"(&_e)[{idx_slot}]; }}"
                    )
                    return CppFunctionCall(name=runtime_name("PART_REF"), args=[tgt_expr, CppLiteral(value=acc)], is_intrinsic=True)
                if is_lhs:
                    return CppSubscript(
                        target=CppReinterpretCast(
                            target_type=f"{real_t}*",
                            inner=CppUnaryOp(op="&", operand=CppParenExpr(inner=tgt_expr)),
                        ),
                        index=CppLiteral(value=str(idx_slot), lit_type="INTEGER"),
                    )
                return CppFunctionCall(
                    name=runtime_name("REAL" if member_name == "re" else "AIMAG"),
                    args=[tgt_expr],
                    is_intrinsic=True,
                )
        if not isinstance(tgt_type, DerivedTypeExpr):
            raise ValueError(f"member access on non-derived type: {tgt_type!r}")
        via_pointer = False
        if tgt_rank == 0:
            tgt_bnode = program.node(tgt_f.node_id)
            tgt_spath = tgt_bnode.syntax.source.node_id.structural_path
            tgt_tag = str(tgt_spath[1]) if isinstance(tgt_spath, tuple) and len(tgt_spath) > 1 else ""
            if tgt_type.polymorphic:
                if (
                    tgt_tag == "Identifier"
                    and source_scalar_str(tgt_bnode.syntax.source, "name").strip().lower() in non_ptr_shadows
                ):
                    via_pointer = False
                else:
                    via_pointer = True
            elif tgt_tag == "Identifier":
                tgt_ref_id = (
                    next((r for r in tgt_bnode.records if isinstance(r, ReferenceID)), None)
                    if isinstance(tgt_bnode.records, tuple)
                    else None
                )
                if tgt_ref_id is not None:
                    tgt_bref = program.reference(tgt_ref_id)
                    if tgt_bref.targets.cases:
                        tgt_eid = guarded_case_value(tgt_bref.targets, bound_node.source_guard)
                        tgt_decls = program.entity(tgt_eid).declarations
                        if tgt_decls:
                            tgt_role = guarded_case_value_or_none(tgt_decls[0].role, bound_node.source_guard)
                            tgt_shape = guarded_case_value_or_none(tgt_decls[0].shape, bound_node.source_guard)
                            tgt_storage = guarded_case_value_or_none(tgt_decls[0].storage, bound_node.source_guard)
                            if (
                                tgt_role is not None
                                and (tgt_role.allocatable or tgt_role.pointer)
                                and source_scalar_str(tgt_bnode.syntax.source, "name").strip().lower()
                                not in non_ptr_shadows
                            ):
                                via_pointer = True
                            elif (
                                tgt_role is not None
                                and not tgt_role.allocatable
                                and not tgt_role.pointer
                                and not isinstance(tgt_shape, ShapeSpec)
                                and isinstance(tgt_storage, StorageID)
                                and tgt_storage.kind in (
                                    StorageKind.COMMON,
                                    StorageKind.EQUIVALENCE,
                                    StorageKind.ENTRY_SHARED,
                                )
                            ):
                                is_cref = tgt_storage.kind in (StorageKind.COMMON, StorageKind.EQUIVALENCE)
                                if tgt_storage.kind is StorageKind.COMMON:
                                    from src.lowering.bound_stmt import is_uncond_module_common_scalar as _iumcs_be

                                    if _iumcs_be(program, tgt_storage, tgt_eid, tgt_bnode.source_guard):
                                        is_cref = False
                                if tgt_storage.kind is StorageKind.ENTRY_SHARED:
                                    eq_sp = program.storage_plan_or_none(tgt_storage)
                                    if eq_sp is not None and len(eq_sp.members) >= 2:
                                        if tgt_role.result:
                                            from src.cpp_ir.emitter import emit_type as _et_be
                                            from src.lowering.bound_array import type_expr_to_cpp as _tet_be

                                            mem_types = {
                                                _et_be(_tet_be(mc.value, int_width, real_width, program=program))
                                                for m in eq_sp.members
                                                for mc in m.type.cases
                                            }
                                            is_cref = len(mem_types) > 1
                                        else:
                                            is_cref = True
                                if is_cref:
                                    tgt_expr = CppMemberAccess(target=tgt_expr, member="_ptr")
                                    via_pointer = True
            elif tgt_tag == "MemberAccess":
                outer_tgt = source_single_field(tgt_bnode.syntax.source, "target")
                outer_mname = source_scalar_str(tgt_bnode.syntax.source, "member").strip().lower()
                if isinstance(outer_tgt, SourceChild) and outer_mname:
                    outer_type = expr_type_in_domain(program, outer_tgt.node_id)
                    if isinstance(outer_type, DerivedTypeExpr):
                        o_layout = program.type_layout(outer_type.type_id)
                        o_comp = next(
                            (
                                mc.value
                                for mgv in o_layout.members
                                for mc in mgv.cases
                                if source_scalar_str(
                                    program.node(mc.value.entity.declaration_node).syntax.source, "name"
                                ).strip().lower() == outer_mname
                            ),
                            None,
                        )
                        if o_comp is None and o_layout.parent_types:
                            for p_gv in o_layout.parent_types:
                                if not p_gv.cases:
                                    continue
                                p_layout = program.type_layout(guarded_case_value(p_gv, bound_node.source_guard))
                                o_comp = next(
                                    (
                                        mc.value
                                        for mgv in p_layout.members
                                        for mc in mgv.cases
                                        if source_scalar_str(
                                            program.node(mc.value.entity.declaration_node).syntax.source, "name"
                                        ).strip().lower() == outer_mname
                                    ),
                                    None,
                                )
                                if o_comp is not None:
                                    break
                        if o_comp is not None:
                            o_decls = program.entity(o_comp.entity).declarations
                            if o_decls:
                                o_role = guarded_case_value_or_none(o_decls[0].role, bound_node.source_guard)
                                if o_role is not None and (o_role.allocatable or o_role.pointer or o_role.polymorphic):
                                    via_pointer = True
        layout = program.type_layout(tgt_type.type_id)
        comp = next(
            (
                mc.value
                for mgv in layout.members
                for mc in mgv.cases
                if source_scalar_str(
                    program.node(mc.value.entity.declaration_node).syntax.source, "name"
                ).strip().lower() == member_name
            ),
            None,
        )
        cpp_member: str | None = None
        parent_chain: list[str] = []
        if comp is None and layout.parent_types:
            cur_expr = tgt_expr
            cur_via = via_pointer
            for p_gv in layout.parent_types:
                if not p_gv.cases:
                    continue
                p_tid = guarded_case_value(p_gv, bound_node.source_guard)
                p_name = program.single_name_for(p_tid.defining_entity).emitted_name
                if p_name.lower() == member_name:
                    if tgt_rank > 0:
                        parent_chain.append(p_name)
                    else:
                        tgt_expr = cur_expr
                        via_pointer = cur_via
                    cpp_member = p_name
                    break
                if tgt_rank > 0:
                    parent_chain.append(p_name)
                else:
                    cur_expr = CppMemberAccess(target=cur_expr, member=p_name, via_pointer=cur_via)
                    cur_via = False
                p_layout = program.type_layout(p_tid)
                comp = next(
                    (
                        mc.value
                        for mgv in p_layout.members
                        for mc in mgv.cases
                        if source_scalar_str(
                            program.node(mc.value.entity.declaration_node).syntax.source, "name"
                        ).strip().lower() == member_name
                    ),
                    None,
                )
                if comp is not None:
                    if tgt_rank == 0:
                        tgt_expr = cur_expr
                        via_pointer = False
                    break
        if comp is None and cpp_member is None:
            raise ValueError(f"unknown component '{member_name}' on type {tgt_type.type_id}")
        if cpp_member is None:
            assert comp is not None
            cpp_member = program.single_name_for(comp.entity).emitted_name
        idx_exprs: list[CppExpression] = []
        slice_args: list[CppExpression] = []
        has_slice = False
        is_scalar_char_comp = False
        if comp is not None and comp.type.cases:
            _comp_te = guarded_comp_type_or_none(comp.type, bound_node.source_guard, program.guard_arena())
            _comp_decls = program.entity(comp.entity).declarations
            _comp_sh = (
                guarded_case_value_or_none(_comp_decls[0].shape, bound_node.source_guard)
                if _comp_decls
                else None
            )
            is_scalar_char_comp = (
                not isinstance(_comp_sh, ShapeSpec)
                and isinstance(_comp_te, IntrinsicTypeExpr)
                and _comp_te.category is IntrinsicCategory.CHARACTER
            )
        if tag == "MemberArrayRef":
            from src.abi.names import open_section_arg
            arr_parts = source_array_subscripts(syntax)
            if (
                is_scalar_char_comp
                and tgt_rank == 0
                and arr_parts is not None
                and len(arr_parts[1]) == 1
                and arr_parts[1][0].is_range
                and arr_parts[1][0].step_node is None
            ):
                _sub_ch = arr_parts[1][0]
                _lo_ch = (
                    lower_bound_expr(program, _sub_ch.lower_node, int_width, real_width, local_vars, optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows)
                    if _sub_ch.lower_node is not None
                    else CppLiteral(value="1", lit_type="INTEGER")
                )
                _base_ch = CppMemberAccess(target=tgt_expr, member=cpp_member, via_pointer=via_pointer)
                if _sub_ch.upper_node is None:
                    res_sub_ch: CppExpression = CppMethodCall(target=_base_ch, method="substr_from", args=[_lo_ch])
                else:
                    _hi_ch = lower_bound_expr(program, _sub_ch.upper_node, int_width, real_width, local_vars, optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows)
                    res_sub_ch = CppMethodCall(target=_base_ch, method="substr", args=[_lo_ch, _hi_ch])
                if source_scalar_bool(syntax, "parenthesized", False):
                    return CppParenExpr(inner=res_sub_ch)
                return res_sub_ch
            if arr_parts is not None:
                for sub in arr_parts[1]:
                    if sub.is_range:
                        has_slice = True
                        lo_s = (
                            lower_bound_expr(program, sub.lower_node, int_width, real_width, local_vars, optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows).render()
                            if sub.lower_node is not None
                            else None
                        )
                        hi_s = (
                            lower_bound_expr(program, sub.upper_node, int_width, real_width, local_vars, optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows).render()
                            if sub.upper_node is not None
                            else None
                        )
                        if sub.step_node is not None:
                            st_s = lower_bound_expr(program, sub.step_node, int_width, real_width, local_vars, optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows).render()
                            slice_args.append(CppLiteral(value=f"{{{lo_s or '1'}, {hi_s or '0'}, {st_s}}}"))
                        else:
                            slice_args.append(CppLiteral(value=open_section_arg(lo_s, hi_s)))
                    elif sub.expr_node is not None:
                        idx_e = lower_bound_expr(program, sub.expr_node, int_width, real_width, local_vars, optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows)
                        idx_exprs.append(idx_e)
                        slice_args.append(idx_e)
            else:
                for idx_item in source_field(syntax, "indices"):
                    if isinstance(idx_item, SourceChild):
                        idx_exprs.append(
                            lower_bound_expr(program, idx_item.node_id, int_width, real_width, local_vars, optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows)
                        )
        use_indices = slice_args if has_slice else idx_exprs
        has_vector = (
            tag == "MemberArrayRef"
            and tgt_rank == 0
            and arr_parts is not None
            and any(
                not sub.is_range
                and sub.expr_node is not None
                and expr_rank_in_domain(program, sub.expr_node) > 0
                for sub in arr_parts[1]
            )
        )
        if tgt_rank > 0:
            acc_captures: list[str] = []
            acc_indices: list[CppExpression] = []
            if use_indices and not has_slice:
                for idx_i, idx_e in enumerate(use_indices):
                    if isinstance(idx_e, (CppLiteral, CppVariableRef)):
                        acc_indices.append(idx_e)
                    else:
                        cap_name = f"_f2c_pidx_{idx_i}"
                        acc_captures.append(f"{cap_name} = {idx_e.render()}")
                        acc_indices.append(CppVariableRef(name=cap_name))
            else:
                acc_indices = list(use_indices)
            elem_target: CppExpression = CppVariableRef(name="_e")
            if parent_chain and comp is not None:
                for p_step in parent_chain:
                    elem_target = CppMemberAccess(target=elem_target, member=p_step)
                acc_node = CppMemberAccess(target=elem_target, member=cpp_member, indices=acc_indices)
            elif parent_chain and len(parent_chain) > 1:
                for p_step in parent_chain[:-1]:
                    elem_target = CppMemberAccess(target=elem_target, member=p_step)
                acc_node = CppMemberAccess(target=elem_target, member=parent_chain[-1], indices=acc_indices)
            else:
                acc_node = CppMemberAccess(target=elem_target, member=cpp_member, indices=acc_indices)
            cap_clause = f"[&, {', '.join(acc_captures)}]" if acc_captures else "[&]"
            acc = f"{cap_clause}(auto& _e) -> decltype(auto) {{ return ({acc_node.render()}); }}"
            res_m: CppExpression = CppFunctionCall(name=runtime_name("PART_REF"), args=[tgt_expr, CppLiteral(value=acc)], is_intrinsic=True)
        elif has_vector and arr_parts is not None:
            from src.lowering.bound_array import cast_to_c_int_if_wide

            base_m = CppMemberAccess(target=tgt_expr, member=cpp_member, via_pointer=via_pointer)
            selectors: list[CppExpression] = []
            for dim_idx, sub in enumerate(arr_parts[1]):
                if not sub.is_range and sub.expr_node is not None:
                    sel_e = lower_bound_expr(
                        program, sub.expr_node, int_width, real_width, local_vars,
                        optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows,
                    )
                    if expr_rank_in_domain(program, sub.expr_node) == 0:
                        sel_e = cast_to_c_int_if_wide(program, sub.expr_node, sel_e, int_width)
                    selectors.append(sel_e)
                else:
                    lo_e: CppExpression = CppStaticCast(
                        target_type="int",
                        inner=(
                            lower_bound_expr(
                                program, sub.lower_node, int_width, real_width, local_vars,
                                optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows,
                            )
                            if sub.lower_node is not None
                            else CppFunctionCall(
                                name=runtime_name("LBOUND", 4, real_width),
                                args=[base_m, CppLiteral(value=str(dim_idx + 1), lit_type="INTEGER")],
                                is_intrinsic=True,
                            )
                        ),
                    )
                    hi_e: CppExpression = CppStaticCast(
                        target_type="int",
                        inner=(
                            lower_bound_expr(
                                program, sub.upper_node, int_width, real_width, local_vars,
                                optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows,
                            )
                            if sub.upper_node is not None
                            else CppFunctionCall(
                                name=runtime_name("UBOUND", 4, real_width),
                                args=[base_m, CppLiteral(value=str(dim_idx + 1), lit_type="INTEGER")],
                                is_intrinsic=True,
                            )
                        ),
                    )
                    rng_args: list[CppExpression] = [lo_e, hi_e]
                    if sub.step_node is not None:
                        rng_args.append(
                            CppStaticCast(
                                target_type="int",
                                inner=lower_bound_expr(
                                    program, sub.step_node, int_width, real_width, local_vars,
                                    optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows,
                                ),
                            )
                        )
                    selectors.append(CppFunctionCall(name=runtime_name("INDEX_RANGE"), args=rng_args, is_intrinsic=True))
            res_m = CppFunctionCall(
                name=runtime_name("VECTOR_SUBSCRIPT_REF" if is_lhs else "VECTOR_SUBSCRIPT"),
                args=[base_m, *selectors],
                is_intrinsic=True,
            )
        else:
            res_m = CppMemberAccess(target=tgt_expr, member=cpp_member, indices=use_indices, via_pointer=via_pointer)
        if source_scalar_bool(syntax, "parenthesized", False):
            return CppParenExpr(inner=res_m)
        return res_m

    if tag == "FunctionCall":
        if local_vars is not None and source_scalar_str(syntax, "name").strip().lower() in local_vars:
            arr_call = lower_array_ref_or_call(
                program,
                node_id,
                syntax,
                tag,
                int_width,
                real_width,
                lambda p, nid, iw, rw, lv: lower_bound_expr(
                    p, nid, iw, rw, lv, optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows
                ),
                lower_scalar_const_value,
                local_vars,
                is_lhs=is_lhs,
                actuals_override=_actuals_override,
            )
            if source_scalar_bool(syntax, "parenthesized", False):
                return CppParenExpr(inner=arr_call)
            return arr_call
        call_plan = program.call_plan_for_node(node_id)
        if call_plan is not None:
            from src.lowering.bound_call import lower_bound_user_func_call
            return lower_bound_user_func_call(
                program, _get_arena(), node_id, call_plan,
                int_width, real_width, local_vars, optional_bindings, non_ptr_shadows=non_ptr_shadows)
        intrinsic_plan = program.intrinsic_plan_for_node(node_id)
        if (intrinsic_plan is not None and _actuals_override is None
                and len(intrinsic_plan.variant.cases) > 1):
            from src.cpp_ir.cpp_types import CppNamedType
            from src.cpp_ir.expressions import CppIifeExpr
            from src.cpp_ir.nodes import CppReturn, CppStatement
            from src.lowering.bound_guards import guarded_statements
            _ic_arena = _get_arena()
            ic_branches: list[tuple[GuardID, list[CppStatement]]] = []
            for vc in intrinsic_plan.variant.cases:
                if _ic_arena.satisfiable(vc.guard) is Proof.NO:
                    continue
                iv = vc.value
                selected_acts = [(act.keyword or None, act.node_id) for act in iv.actuals]
                arg_t_map = {
                    act.node_id: at
                    for act, at in zip(iv.actuals, iv.arg_types)
                    if isinstance(at, IntrinsicTypeExpr)
                }
                arg_r_map = {
                    act.node_id: shape_state_rank(ash)
                    for act, ash in zip(iv.actuals, iv.arg_shapes)
                }
                res_t_ov = iv.result_type if isinstance(iv.result_type, IntrinsicTypeExpr) else None
                res_r_ov = shape_state_rank(iv.result_shape)
                branch = lower_bound_expr(
                    program, node_id, int_width, real_width, local_vars,
                    is_lhs=is_lhs, in_io_list=in_io_list, optional_bindings=optional_bindings,
                    non_ptr_shadows=non_ptr_shadows,
                    _actuals_override=tuple(selected_acts),
                    _result_type_override=res_t_ov,
                    _result_rank_override=res_r_ov,
                    _argument_type_overrides=arg_t_map,
                    _argument_rank_overrides=arg_r_map,
                )
                ic_branches.append((vc.guard, [CppReturn(value_expr=branch)]))
            if ic_branches:
                if len(ic_branches) == 1 or all(b[1] == ic_branches[0][1] for b in ic_branches[1:]):
                    first_ic_ret = ic_branches[0][1][0]
                    if isinstance(first_ic_ret, CppReturn) and first_ic_ret.value_expr is not None:
                        return first_ic_ret.value_expr
                return CppIifeExpr(
                    stmts=guarded_statements(program, _ic_arena, bound_node.source_guard, ic_branches),
                    return_type=CppNamedType("decltype(auto)") if is_lhs else None,
                )
        result_type_facts = program.expr_guarded_type(node_id)
        result_shape_facts = program.expr_guarded_shape(node_id)
        result_rank_cases = (
            [(c.guard, shape_state_rank(c.value)) for c in result_shape_facts.cases]
            if result_shape_facts is not None else ()
        )
        if (_actuals_override is None and (source_has_guarded_actuals(syntax)
                or (result_type_facts is not None and len(result_type_facts.cases) > 1)
                or len({r for _g, r in result_rank_cases}) > 1)):
            from src.cpp_ir.cpp_types import CppNamedType
            from src.cpp_ir.expressions import CppIifeExpr
            from src.cpp_ir.nodes import CppReturn, CppStatement
            from src.lowering.bound_guards import guarded_statements
            _act_arena = _get_arena()
            type_facts = result_type_facts
            branches: list[tuple[GuardID, list[CppStatement]]] = []
            for actual_guard, selected in source_actual_variants(
                    syntax, _act_arena, bound_node.source_guard, lambda node: program.node(node).source_guard):
                argument_states: list[tuple[GuardID, dict[NodeID, IntrinsicTypeExpr], dict[NodeID, int]]] = [
                    (actual_guard, {}, {})]
                for _keyword, argument_node in selected:
                    argument_types = program.expr_guarded_type(argument_node)
                    argument_shapes = program.expr_guarded_shape(argument_node)
                    argument_bound = program.node(argument_node)
                    ref_id = (next((record for record in argument_bound.records if isinstance(record, ReferenceID)), None)
                              if isinstance(argument_bound.records, tuple) else None)
                    reference = program.reference(ref_id) if ref_id is not None else None
                    if argument_types is None and reference is not None:
                        argument_types = reference.value_type
                    typed = ([(case.guard, case.value) for case in argument_types.cases]
                             if argument_types else [(actual_guard, expr_type_in_domain(program, argument_node))])
                    ranked = ([(case.guard, shape_state_rank(case.value)) for case in argument_shapes.cases]
                              if argument_shapes else [(actual_guard, expr_rank_in_domain(program, argument_node))])
                    next_states = []
                    for state_guard, state_types, state_ranks in argument_states:
                        for arg_type_guard, arg_type in typed:
                            for arg_rank_guard, arg_rank in ranked:
                                active = _act_arena.and_(state_guard, arg_type_guard, arg_rank_guard)
                                if _act_arena.satisfiable(active) is Proof.NO:
                                    continue
                                if (
                                    arg_type is not None
                                    and not isinstance(arg_type, IntrinsicTypeExpr)
                                    and (source_scalar_str(syntax, "name") or source_scalar_str(syntax, "base_name")).strip().upper() != "REDUCE"
                                ):
                                    raise ValueError("conditional intrinsic has unsupported argument type")
                                next_types = dict(state_types)
                                if isinstance(arg_type, IntrinsicTypeExpr):
                                    next_types[argument_node] = arg_type
                                next_ranks = dict(state_ranks)
                                next_ranks[argument_node] = arg_rank
                                next_states.append((active, next_types, next_ranks))
                    argument_states = next_states
                types = ([(case.guard, case.value) for case in type_facts.cases]
                         if type_facts else [(actual_guard, expr_type_in_domain(program, node_id))])
                ranks = (result_rank_cases
                         if result_rank_cases else [(actual_guard, expr_rank_in_domain(program, node_id))])
                for state_guard, arg_types_map, arg_ranks_map in argument_states:
                    for type_guard, selected_type in types:
                        for rank_guard, selected_rank in ranks:
                            active = _act_arena.and_(state_guard, type_guard, rank_guard)
                            if _act_arena.satisfiable(active) is Proof.NO:
                                continue
                            if selected_type is not None and not isinstance(selected_type, IntrinsicTypeExpr):
                                raise ValueError("conditional intrinsic has unsupported result type")
                            branch = lower_bound_expr(program, node_id, int_width, real_width, local_vars,
                                is_lhs=is_lhs, in_io_list=in_io_list, optional_bindings=optional_bindings,
                                non_ptr_shadows=non_ptr_shadows,
                                _actuals_override=selected, _result_type_override=selected_type,
                                _result_rank_override=selected_rank, _argument_type_overrides=arg_types_map,
                                _argument_rank_overrides=arg_ranks_map, arena=_act_arena)
                            branches.append((active, [CppReturn(value_expr=branch)]))
            if branches and (len(branches) == 1 or all(b[1] == branches[0][1] for b in branches[1:])):
                first_ret = branches[0][1][0]
                if isinstance(first_ret, CppReturn) and first_ret.value_expr is not None:
                    return first_ret.value_expr
            return CppIifeExpr(stmts=guarded_statements(program, _act_arena, bound_node.source_guard, branches),
                               return_type=CppNamedType("decltype(auto)") if is_lhs else None)
        def _is_intrinsic_proc_entity(eid_chk: EntityID) -> bool:
            if not program.has_entity(eid_chk):
                return False
            ent_chk = program.entity(eid_chk)
            return bool(ent_chk.declarations) and any(
                rc.value.intrinsic and not rc.value.external
                for decl_c in ent_chk.declarations
                for rc in decl_c.role.cases
            )

        has_entity_ref = (
            isinstance(bound_node.records, tuple)
            and any(
                isinstance(rec, ReferenceID)
                and not (
                    tag == "FunctionCall"
                    and (tcases := program.reference(rec).targets.cases)
                    and (
                        (tcases[0].value.kind is EntityKind.SYNTHETIC and not program.entity(tcases[0].value).declarations)
                        or _is_intrinsic_proc_entity(tcases[0].value)
                    )
                )
                for rec in bound_node.records
            )
        )
        has_local_array_ref = (
            local_vars is not None
            and source_scalar_str(syntax, "name").strip().lower() in local_vars
        )
        if has_entity_ref or has_local_array_ref:
            arr_call = lower_array_ref_or_call(
                program,
                node_id,
                syntax,
                tag,
                int_width,
                real_width,
                lambda p, nid, iw, rw, lv: lower_bound_expr(
                    p, nid, iw, rw, lv, optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows
                ),
                lower_scalar_const_value,
                local_vars,
                is_lhs=is_lhs,
                actuals_override=_actuals_override,
            )
            if source_scalar_bool(syntax, "parenthesized", False):
                return CppParenExpr(inner=arr_call)
            return arr_call

        const_val = expr_const_in_domain(program, node_id)
        _fold_name = (source_scalar_str(syntax, "name") or source_scalar_str(syntax, "base_name")).strip().upper()
        if const_val is not None and _fold_name in _EXECUTABLE_MATH_INTRINSICS:
            const_val = None
        if const_val is not None:
            res_c = _lower_const_value(const_val, expr_type_in_domain(program, node_id), int_width, real_width)
            if source_scalar_bool(syntax, "parenthesized", False):
                return CppParenExpr(inner=res_c)
            return res_c

        fn_name_pre = (
            source_scalar_str(syntax, "name") or source_scalar_str(syntax, "base_name")
        ).strip().upper()
        has_intrinsic_ref_pre = isinstance(bound_node.records, tuple) and any(
            isinstance(rec, ReferenceID)
            and any(_is_intrinsic_proc_entity(tc.value) for tc in program.reference(rec).targets.cases)
            for rec in bound_node.records
        )
        expr_t_ctor = expr_type_in_domain(program, node_id)
        if (
            isinstance(expr_t_ctor, DerivedTypeExpr)
            and expr_rank_in_domain(program, node_id) == 0
            and expr_t_ctor.type_id.defining_entity.kind is EntityKind.DERIVED_TYPE
            and fn_name_pre not in (
                "TRANSFER", "MERGE", "NULL", "RESHAPE", "PACK",
                "UNPACK", "SPREAD", "CSHIFT", "EOSHIFT", "TRANSPOSE", "REDUCE",
            )
            and not has_intrinsic_ref_pre
        ):
            from src.abi.names import class_descriptor_make_tagged_fn_name, poly_pack_fn_name
            from src.hir.semantic_values import UnlimitedPolymorphicTypeExpr as _UPTE_ctor
            from src.type_mapping import poly_tag_for_cpp_type
            ctor_actuals = list(_actuals_override) if _actuals_override is not None else _extract_call_actuals(syntax)
            ctor_kw_map: dict[str, tuple[CppExpression, TypeExpr | None, NodeID | None]] = {}
            ctor_pos_exprs: list[tuple[CppExpression, TypeExpr | None, NodeID | None]] = []
            for ctor_kw, arg_nid in ctor_actuals:
                arg_expr = lower_bound_expr(
                    program, arg_nid, int_width, real_width, local_vars, optional_bindings=optional_bindings
                )
                arg_t = expr_type_in_domain(program, arg_nid)
                if ctor_kw is not None:
                    ctor_kw_map[ctor_kw.lower()] = (arg_expr, arg_t, arg_nid)
                else:
                    ctor_pos_exprs.append((arg_expr, arg_t, arg_nid))
            pos_cursor = 0

            def _pack_ctor_elem(
                val_e: CppExpression,
                arg_t: TypeExpr | None,
                comp_t: TypeExpr | None,
                comp_rank: int = 0,
                *,
                comp_is_alloc_or_ptr: bool = False,
            ) -> CppExpression:
                if isinstance(val_e, CppLiteral) and val_e.value.strip() == "nullptr" and comp_is_alloc_or_ptr:
                    return CppFunctionCall(name=runtime_name("NULL"), args=[], is_intrinsic=True)
                if comp_rank > 0:
                    return val_e
                if isinstance(val_e, CppLiteral) and val_e.value.strip() in ("nullptr", "0", "{}"):
                    if isinstance(arg_t, DerivedTypeExpr) or (
                        isinstance(comp_t, (_UPTE_ctor, DerivedTypeExpr))
                        and val_e.value.strip() in ("nullptr", "{}")
                    ):
                        return val_e
                if isinstance(comp_t, DerivedTypeExpr) and comp_t.polymorphic:
                    if arg_t is not None and not (isinstance(arg_t, DerivedTypeExpr) and arg_t.polymorphic):
                        return CppFunctionCall(
                            name=class_descriptor_make_tagged_fn_name(),
                            args=[val_e],
                            is_intrinsic=True,
                        )
                    return val_e
                if not isinstance(comp_t, _UPTE_ctor) or arg_t is None:
                    return val_e
                if isinstance(arg_t, _UPTE_ctor):
                    return val_e
                arg_cpp = type_expr_to_cpp(arg_t, int_width, real_width, program=program)
                tag_info = poly_tag_for_cpp_type(arg_cpp)
                if tag_info is None:
                    return val_e
                return CppFunctionCall(
                    name=poly_pack_fn_name(),
                    args=[val_e, CppLiteral(value=tag_info[0])],
                    is_intrinsic=True,
                )

            def _build_struct_init(tid: TypeID) -> CppAggregateInit:
                nonlocal pos_cursor
                ly = program.type_layout(tid)
                s_cpp_name = program.single_name_for(tid.defining_entity).emitted_name
                elems: list[CppExpression] = []
                if ly.parent_types and ly.parent_types[0].cases:
                    p_tid = guarded_case_value(ly.parent_types[0], bound_node.source_guard)
                    p_name = program.single_name_for(p_tid.defining_entity).emitted_name.lower()
                    if p_name in ctor_kw_map:
                        elems.append(ctor_kw_map[p_name][0])
                    elif (
                        pos_cursor < len(ctor_pos_exprs)
                        and isinstance((pos_t := ctor_pos_exprs[pos_cursor][1]), DerivedTypeExpr)
                        and pos_t.type_id == p_tid
                    ):
                        elems.append(ctor_pos_exprs[pos_cursor][0])
                        pos_cursor += 1
                    else:
                        elems.append(_build_struct_init(p_tid))
                ordered_comps = sorted(
                    (c for mgv in ly.members if (c := guarded_case_value_or_none(mgv, bound_node.source_guard)) is not None),
                    key=lambda c: c.source_order,
                )
                for comp in ordered_comps:
                    cname = source_scalar_str(
                        program.node(comp.entity.declaration_node).syntax.source, "name"
                    ).strip().lower()
                    comp_t = guarded_comp_type_or_none(comp.type, bound_node.source_guard, program.guard_arena())
                    kw_entry = ctor_kw_map.get(cname)
                    val_e: CppExpression | None = None
                    val_t: TypeExpr | None = None
                    val_nid: NodeID | None = None
                    if kw_entry is not None:
                        val_e, val_t, val_nid = kw_entry
                    elif pos_cursor < len(ctor_pos_exprs):
                        val_e, val_t, val_nid = ctor_pos_exprs[pos_cursor]
                        pos_cursor += 1
                    if val_e is None:
                        cdecls = program.entity(comp.entity).declarations
                        if cdecls:
                            ival = guarded_case_value_or_none(cdecls[0].initializer, bound_node.source_guard)
                            if isinstance(ival, Initializer) and ival.source_nodes:
                                val_nid = ival.source_nodes[0]
                                val_t = expr_type_in_domain(program, val_nid)
                                val_e = lower_bound_expr(
                                    program, val_nid, int_width, real_width, local_vars, optional_bindings=optional_bindings
                                )
                        if val_e is None:
                            val_e = CppLiteral(value="{}")
                    comp_shape = guarded_case_value_or_none(comp.shape, bound_node.source_guard)
                    comp_rank = len(comp_shape.dimensions) if isinstance(comp_shape, ShapeSpec) else 0
                    comp_decls = program.entity(comp.entity).declarations
                    comp_is_ap = bool(
                        comp_decls
                        and any(
                            rc.value.allocatable or rc.value.pointer or rc.value.polymorphic
                            for rc in comp_decls[0].role.cases
                        )
                    )
                    elems.append(_pack_ctor_elem(val_e, val_t, comp_t, comp_rank, comp_is_alloc_or_ptr=comp_is_ap))
                return CppAggregateInit(type_name=s_cpp_name, elements=elems)

            res_agg: CppExpression = _build_struct_init(expr_t_ctor.type_id)
            if source_scalar_bool(syntax, "parenthesized", False):
                return CppParenExpr(inner=res_agg)
            return res_agg

        fn_name = (
            source_scalar_str(syntax, "name") or source_scalar_str(syntax, "base_name")
        ).strip().upper()
        if isinstance(bound_node.records, tuple):
            for rec in bound_node.records:
                if not isinstance(rec, ReferenceID):
                    continue
                bref_fn = program.reference(rec)
                for tc_fn in bref_fn.targets.cases:
                    if _is_intrinsic_proc_entity(tc_fn.value):
                        orig_intr = source_scalar_str(
                            program.node(tc_fn.value.declaration_node).syntax.source, "name"
                        ).strip()
                        if orig_intr:
                            fn_name = orig_intr.upper()
                        break
        actuals = list(_actuals_override) if _actuals_override is not None else _extract_call_actuals(syntax)
        if fn_name in VALUE_KIND_INTRINSICS and any(kw is not None for kw, _ in actuals):
            dummy_names, _ = KEYWORD_DUMMY_ORDER[fn_name]
            bit_actuals = _bind_call_args(actuals, dummy_names)
            actuals = [(None, bit_actuals[name]) for name in dummy_names if name in bit_actuals]
        if fn_name in ("ALLOCATED", "ASSOCIATED", "SAME_TYPE_AS", "EXTENDS_TYPE_OF"):
            is_proc_assoc = False
            if fn_name == "ASSOCIATED" and len(actuals) == 2:
                for _, a_nid in actuals:
                    a_bn = program.node(a_nid)
                    if isinstance(a_bn.records, tuple):
                        a_ref = next((r for r in a_bn.records if isinstance(r, ReferenceID)), None)
                        if a_ref is not None and program.reference(a_ref).targets.cases:
                            a_eid = guarded_case_value_or_none(program.reference(a_ref).targets, bound_node.source_guard)
                            if a_eid is not None and a_eid.kind is EntityKind.PROCEDURE:
                                is_proc_assoc = True
                                break
            dyn_args = [
                (
                    lower_proc_target_expr(
                        program, nid, int_width, real_width,
                        local_vars=local_vars, optional_bindings=optional_bindings,
                        non_ptr_shadows=non_ptr_shadows,
                    )
                    if is_proc_assoc and arg_idx == 1
                    else lower_bound_expr(
                        program, nid, int_width, real_width, local_vars,
                        optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows,
                    )
                )
                for arg_idx, (_kw, nid) in enumerate(actuals)
            ]
            return CppFunctionCall(name=runtime_name(fn_name, int_width, real_width), args=dyn_args, is_intrinsic=True)
        if fn_name == "NULL":
            return CppLiteral(value="nullptr")
        if fn_name == "PRESENT":
            if optional_bindings is None or len(actuals) != 1:
                raise ValueError("PRESENT requires optional argument bindings")
            arg_node = program.node(actuals[0][1])
            ref_id = (next((rec for rec in arg_node.records if isinstance(rec, ReferenceID)), None)
                      if isinstance(arg_node.records, tuple) else None)
            if ref_id is None:
                raise ValueError("PRESENT argument has no bound reference")
            eid = guarded_case_value(program.reference(ref_id).targets, bound_node.source_guard)
            if eid in optional_bindings.optional_value_flags:
                return CppVariableRef(name=optional_bindings.optional_value_flags[eid])
            if eid in optional_bindings.optional_ptr_names:
                return CppFunctionCall(name=runtime_name("PRESENT"), args=[
                    CppVariableRef(name=optional_bindings.optional_ptr_names[eid])], is_intrinsic=True)
            raise ValueError("PRESENT argument is not an optional dummy")
        arr_or_el = lower_array_or_elemental_call(
            program,
            node_id,
            syntax,
            fn_name,
            actuals,
            int_width,
            real_width,
            lambda p, nid, iw, rw, lv: lower_bound_expr(
                p, nid, iw, rw, lv, optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows
            ),
            local_vars,
            result_type_override=_result_type_override,
            result_rank_override=_result_rank_override,
            argument_type_overrides=_argument_type_overrides,
            argument_rank_overrides=_argument_rank_overrides,
            optional_bindings=optional_bindings,
        )
        if arr_or_el is not None:
            if source_scalar_bool(syntax, "parenthesized", False):
                return CppParenExpr(inner=arr_or_el)
            return arr_or_el
        if fn_name in ("INDEX", "SCAN", "VERIFY"):
            sec_key = "substring" if fn_name == "INDEX" else "set"
            bound_isv = _bind_call_args(actuals, ("string", sec_key, "back", "kind"))
            value_nodes = [
                bound_isv[k]
                for k in ("string", sec_key, "back")
                if k in bound_isv
            ]
        elif fn_name == "SELECTED_REAL_KIND" and any(act_kw is not None for act_kw, _nid in actuals):
            bound_srk = _bind_call_args(actuals, ("p", "r", "radix"))
            srk_order = ("p", "r", "radix")
            srk_defaults = {"p": "0", "r": "0", "radix": "2"}
            max_srk = max((i for i, k in enumerate(srk_order) if k in bound_srk), default=-1)
            value_nodes = []
            arg_types = []
            res_type = _result_type_override or expr_type_in_domain(program, node_id)
            res_kw = _explicit_kind_width(res_type)
            srk_args: list[CppExpression] = []
            for k in srk_order[: max_srk + 1]:
                if k in bound_srk:
                    srk_args.append(
                        lower_bound_expr(
                            program, bound_srk[k], int_width, real_width, local_vars,
                            optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows,
                        )
                    )
                else:
                    srk_args.append(CppLiteral(value=srk_defaults[k], lit_type="INTEGER"))
            res_fn_srk = CppFunctionCall(
                name=runtime_name(fn_name, int_width, real_width),
                args=srk_args,
                is_intrinsic=True,
            )
            if source_scalar_bool(syntax, "parenthesized", False):
                return CppParenExpr(inner=res_fn_srk)
            return res_fn_srk
        else:
            kind_idx: int | None = None
            for idx, (act_kw, _nid) in enumerate(actuals):
                if act_kw == "kind":
                    kind_idx = idx
                    break
            if kind_idx is None:
                if fn_name in KIND_SELECTOR_VALUE_ARITY and len(actuals) > KIND_SELECTOR_VALUE_ARITY[fn_name]:
                    kind_idx = KIND_SELECTOR_VALUE_ARITY[fn_name]
                elif fn_name in ("INT", "REAL") and len(actuals) == 2:
                    kind_idx = 1

            value_nodes = [nid for idx, (_kw, nid) in enumerate(actuals) if idx != kind_idx]
        arg_types = [(_argument_type_overrides or {}).get(nid, expr_type_in_domain(program, nid)) for nid in value_nodes]
        res_type = _result_type_override or expr_type_in_domain(program, node_id)
        res_kw = _explicit_kind_width(res_type)

        def _is_boz_lit_node(nid: NodeID) -> bool:
            sn = program.node(nid).syntax.source
            sp = sn.node_id.structural_path
            if len(sp) <= 1 or str(sp[1]) != "Literal":
                return False
            rf = source_single_field(sn, "raw")
            return (
                isinstance(rf, SourceScalarValue)
                and isinstance(rf.value, str)
                and rf.value.strip().lower().startswith(("0x", "0b", "0o"))
            )

        lowered_args: list[CppExpression]
        def _is_proc_entity_arg(nid_p: NodeID) -> bool:
            if fn_name not in ("LOC", "C_FUNLOC"):
                return False
            bn_p = program.node(nid_p)
            syn_p = bn_p.syntax.source
            sp_p = syn_p.node_id.structural_path
            if len(sp_p) <= 1 or str(sp_p[1]) != "Identifier" or not isinstance(bn_p.records, tuple):
                return False
            for r_p in bn_p.records:
                if isinstance(r_p, ReferenceID) and program.reference(r_p).targets.cases:
                    eid_p = guarded_case_value_or_none(program.reference(r_p).targets, bn_p.source_guard)
                    if eid_p is not None and eid_p.kind is EntityKind.PROCEDURE:
                        return True
                    if eid_p is not None and program.has_entity(eid_p):
                        if any(
                            rc.value.external or rc.value.entity_kind is EntityKind.PROCEDURE
                            for d_p in program.entity(eid_p).declarations
                            for rc in d_p.role.cases
                        ):
                            return True
            return False

        proc_arg_flags = [_is_proc_entity_arg(nid) for nid in value_nodes]
        if fn_name in TYPE_ONLY_INQUIRY_INTRINSICS and value_nodes and expr_rank_in_domain(program, value_nodes[0]) > 0:
            elem_t_iq = arg_types[0]
            if elem_t_iq is not None:
                from src.cpp_ir.emitter import emit_type
                elem_cpp_s = emit_type(type_expr_to_cpp(elem_t_iq, int_width, real_width, program=program))
                lowered_args = [CppAggregateInit(type_name=elem_cpp_s, elements=[])]
            else:
                lowered_args = [
                    lower_bound_expr(
                        program, nid, int_width, real_width, local_vars,
                        optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows,
                    )
                    for nid in value_nodes
                ]
        else:
            lowered_args = [
                (
                    lower_proc_target_expr(
                        program, nid, int_width, real_width,
                        local_vars=local_vars, optional_bindings=optional_bindings,
                        non_ptr_shadows=non_ptr_shadows,
                    )
                    if is_proc_a
                    else lower_bound_expr(
                        program, nid, int_width, real_width, local_vars,
                        optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows,
                    )
                )
                for nid, is_proc_a in zip(value_nodes, proc_arg_flags)
            ]
        if fn_name in VALUE_KIND_INTRINSICS and lowered_args:
            lowered_args[0] = project_bit_value_kind(lowered_args[0], arg_types[0], int_width)
        elif fn_name in MASK_KIND_INTRINSICS and lowered_args:
            lowered_args[0] = project_bit_value_kind(lowered_args[0], res_type, int_width)
        if fn_name in BOZ_CONVERSION_VALUE_ARITY:
            boz_w = BOZ_FIXED_RESULT_WIDTH.get(fn_name) or res_kw or real_width
            if boz_w in (4, 8):
                boz_target = default_real_type_name(boz_w)
                boz_int = default_int_type_name(boz_w)
                for bi, nid_b in enumerate(value_nodes):
                    if bi < BOZ_CONVERSION_VALUE_ARITY[fn_name] and _is_boz_lit_node(nid_b):
                        lowered_args[bi] = CppFunctionCall(
                            name=runtime_name("TRANSFER", int_width, real_width),
                            args=[
                                CppStaticCast(target_type=boz_int, inner=lowered_args[bi]),
                                CppLiteral(value=f"{boz_target}{{}}"),
                            ],
                            is_intrinsic=True,
                        )
        from src.intrinsics import BUILTIN_ARG_STRATEGY
        arg_strategy = BUILTIN_ARG_STRATEGY.get(fn_name.lower(), "")
        if fn_name == "IS_CONTIGUOUS" and len(value_nodes) == 1:
            op_nid_ic = value_nodes[0]
            op_bn_ic = program.node(op_nid_ic)
            op_syn_ic = op_bn_ic.syntax.source
            op_st_ic = op_syn_ic.node_id.structural_path
            if (
                len(op_st_ic) > 1
                and str(op_st_ic[1]) == "ArrayRef"
                and isinstance(op_bn_ic.records, tuple)
            ):
                op_ref_id = next((r for r in op_bn_ic.records if isinstance(r, ReferenceID)), None)
                op_parts_ic = source_array_subscripts(op_syn_ic)
                if (
                    op_ref_id is not None
                    and op_parts_ic is not None
                    and len(op_parts_ic[1]) == 1
                    and op_parts_ic[1][0].is_range
                    and program.reference(op_ref_id).targets.cases
                ):
                    op_eid_ic = guarded_case_value_or_none(
                        program.reference(op_ref_id).targets, op_bn_ic.source_guard
                    )
                    if op_eid_ic is not None and program.has_entity(op_eid_ic) and program.entity(op_eid_ic).declarations:
                        op_decl_ic = program.entity(op_eid_ic).declarations[0]
                        op_role_ic = guarded_case_value_or_none(op_decl_ic.role, op_bn_ic.source_guard)
                        op_shape_ic = guarded_case_value_or_none(op_decl_ic.shape, op_bn_ic.source_guard)
                        if (
                            op_role_ic is not None
                            and op_role_ic.pointer
                            and not op_role_ic.dummy
                            and isinstance(op_shape_ic, ShapeSpec)
                            and len(op_shape_ic.dimensions) == 1
                        ):
                            base_np_ic = program.single_name_for(op_eid_ic)
                            base_name_ic = (
                                local_vars.get(base_np_ic.emitted_name.lower(), base_np_ic.emitted_name)
                                if local_vars
                                else base_np_ic.emitted_name
                            )
                            step_nid_ic = op_parts_ic[1][0].step_node
                            step_expr_ic: CppExpression = (
                                CppStaticCast(
                                    target_type="int",
                                    inner=lower_bound_expr(
                                        program, step_nid_ic, int_width, real_width, local_vars,
                                        optional_bindings=optional_bindings, non_ptr_shadows=non_ptr_shadows,
                                    ),
                                )
                                if step_nid_ic is not None
                                else CppLiteral(value="1", lit_type="INTEGER")
                            )
                            sec_res: CppExpression = CppMethodCall(
                                target=CppVariableRef(name=base_name_ic, module_name=base_np_ic.module_name),
                                method="section_contiguous",
                                args=[step_expr_ic],
                            )
                            if res_kw is not None and res_kw != 4:
                                sec_res = CppFunctionCall(
                                    name=default_logical_type_name(res_kw),
                                    args=[sec_res],
                                    is_intrinsic=True,
                                )
                            return CppParenExpr(inner=sec_res) if source_scalar_bool(syntax, "parenthesized", False) else sec_res

        if arg_strategy == "addr_for_scalar":
            def _addr_scalar_arg(nid: NodeID, arg_expr: CppExpression, is_proc_a: bool) -> CppExpression:
                if is_proc_a:
                    return arg_expr
                if expr_rank_in_domain(program, nid) > 0:
                    return CppMethodCall(target=arg_expr, method="data")
                if fn_name == "LOC":
                    bn_l = program.node(nid)
                    syn_l = bn_l.syntax.source
                    sp_l = syn_l.node_id.structural_path
                    if len(sp_l) > 1 and str(sp_l[1]) == "Identifier" and isinstance(bn_l.records, tuple):
                        ref_l = next((r for r in bn_l.records if isinstance(r, ReferenceID)), None)
                        if ref_l is not None and program.reference(ref_l).targets.cases:
                            eid_l = guarded_case_value_or_none(program.reference(ref_l).targets, bn_l.source_guard)
                            if eid_l is not None and program.has_entity(eid_l) and program.entity(eid_l).declarations:
                                decl_l = program.entity(eid_l).declarations[0]
                                role_l = guarded_case_value_or_none(decl_l.role, bn_l.source_guard)
                                typ_l = guarded_comp_type_or_none(decl_l.type, bn_l.source_guard, program.guard_arena())
                                shp_l = guarded_case_value_or_none(decl_l.shape, bn_l.source_guard)
                                is_ch_l = isinstance(typ_l, IntrinsicTypeExpr) and typ_l.category is IntrinsicCategory.CHARACTER
                                is_poly_l = isinstance(typ_l, UnlimitedPolymorphicTypeExpr) or (
                                    isinstance(typ_l, DerivedTypeExpr) and typ_l.polymorphic
                                )
                                if (
                                    role_l is not None
                                    and role_l.dummy
                                    and not role_l.optional
                                    and not role_l.value
                                    and not role_l.pointer
                                    and not role_l.allocatable
                                    and not is_ch_l
                                    and not is_poly_l
                                    and not isinstance(shp_l, ShapeSpec)
                                    and isinstance(arg_expr, CppVariableRef)
                                    and not arg_expr.module_name
                                ):
                                    from src.abi.calling import param_void_ptr_name as _pvpn_loc
                                    from src.cpp_ir.nodes import CppParam as _CppParam_loc

                                    p_lname = arg_expr.name.lower()
                                    p_vname = _pvpn_loc(
                                        _CppParam_loc(name=p_lname, cpp_name=p_lname, type=CppFundamentalType("void", 0))
                                    )
                                    return CppVariableRef(name=p_vname)
                return CppUnaryOp(op="&", operand=arg_expr)

            lowered_args = [
                _addr_scalar_arg(nid, arg_expr, is_proc_a)
                for nid, arg_expr, is_proc_a in zip(value_nodes, lowered_args, proc_arg_flags)
            ]
        elif fn_name == "LOC":
            def _loc_scalar_arg(nid: NodeID, arg_expr: CppExpression, is_proc_a: bool) -> CppExpression:
                if not is_proc_a:
                    bn_c = program.node(nid)
                    syn_c = bn_c.syntax.source
                    sp_c = syn_c.node_id.structural_path
                    if len(sp_c) > 1 and str(sp_c[1]) == "Identifier" and isinstance(bn_c.records, tuple):
                        ref_c = next((r for r in bn_c.records if isinstance(r, ReferenceID)), None)
                        if ref_c is not None and program.reference(ref_c).targets.cases:
                            eid_c = guarded_case_value_or_none(program.reference(ref_c).targets, bn_c.source_guard)
                            if eid_c is not None and program.has_entity(eid_c):
                                from src.lowering.bound_array import cray_pointee_info

                                cray_info = cray_pointee_info(program, eid_c)
                                if cray_info is not None:
                                    ptr_eid, _mem = cray_info
                                    ptr_np = program.single_name_for(ptr_eid)
                                    return CppReinterpretCast(
                                        target_type="void*",
                                        inner=CppStaticCast(
                                            target_type="uintptr_t",
                                            inner=CppVariableRef(
                                                name=ptr_np.emitted_name,
                                                safe_name=ptr_np.emitted_name,
                                                module_name=ptr_np.module_name,
                                            ),
                                        ),
                                    )
                if is_proc_a or expr_rank_in_domain(program, nid) > 0:
                    return arg_expr
                bn_l = program.node(nid)
                syn_l = bn_l.syntax.source
                sp_l = syn_l.node_id.structural_path
                if len(sp_l) > 1 and str(sp_l[1]) == "Identifier" and isinstance(bn_l.records, tuple):
                    ref_l = next((r for r in bn_l.records if isinstance(r, ReferenceID)), None)
                    if ref_l is not None and program.reference(ref_l).targets.cases:
                        eid_l = guarded_case_value_or_none(program.reference(ref_l).targets, bn_l.source_guard)
                        if eid_l is not None and program.has_entity(eid_l) and program.entity(eid_l).declarations:
                            decl_l = program.entity(eid_l).declarations[0]
                            role_l = guarded_case_value_or_none(decl_l.role, bn_l.source_guard)
                            typ_l = guarded_comp_type_or_none(decl_l.type, bn_l.source_guard, program.guard_arena())
                            shp_l = guarded_case_value_or_none(decl_l.shape, bn_l.source_guard)
                            is_ch_l = isinstance(typ_l, IntrinsicTypeExpr) and typ_l.category is IntrinsicCategory.CHARACTER
                            is_poly_l = isinstance(typ_l, UnlimitedPolymorphicTypeExpr) or (
                                isinstance(typ_l, DerivedTypeExpr) and typ_l.polymorphic
                            )
                            if (
                                role_l is not None
                                and role_l.dummy
                                and not role_l.optional
                                and not role_l.value
                                and not role_l.pointer
                                and not role_l.allocatable
                                and not is_ch_l
                                and not is_poly_l
                                and not isinstance(shp_l, ShapeSpec)
                                and isinstance(arg_expr, CppVariableRef)
                                and not arg_expr.module_name
                            ):
                                from src.abi.calling import param_void_ptr_name as _pvpn_loc
                                from src.cpp_ir.cpp_types import CppFundamentalType as _CppFT_loc
                                from src.cpp_ir.nodes import CppParam as _CppParam_loc

                                p_lname = arg_expr.name.lower()
                                p_vname = _pvpn_loc(
                                    _CppParam_loc(name=p_lname, cpp_name=p_lname, type=_CppFT_loc("void", 0))
                                )
                                return CppVariableRef(name=p_vname)
                return arg_expr

            lowered_args = [
                _loc_scalar_arg(nid, arg_expr, is_proc_a)
                for nid, arg_expr, is_proc_a in zip(value_nodes, lowered_args, proc_arg_flags)
            ]

        if fn_name in ("CMPLX", "DCMPLX"):
            has_kind_sel = any(kw == "kind" for kw, _ in actuals) or (fn_name == "CMPLX" and len(actuals) >= 3)
            if fn_name == "DCMPLX":
                w = 8
            elif has_kind_sel:
                w = res_kw if res_kw is not None else real_width
            else:
                a0_kw = (
                    _explicit_kind_width(arg_types[0])
                    if (
                        arg_types
                        and isinstance(arg_types[0], IntrinsicTypeExpr)
                        and arg_types[0].category is not IntrinsicCategory.COMPLEX
                    )
                    else None
                )
                w = a0_kw if a0_kw is not None else real_width
            res_fn: CppExpression = CppFunctionCall(
                name=complex_ctor_for_kind(w),
                args=lowered_args,
                is_intrinsic=True,
            )
        elif fn_name in ("INDEX", "SCAN", "VERIFY"):
            iw = res_kw if res_kw is not None else int_width
            res_fn = CppFunctionCall(
                name=runtime_name(fn_name, iw, real_width),
                args=lowered_args,
                is_intrinsic=True,
            )
        elif fn_name in ("INT", "IFIX", "IDINT"):
            int_args = lowered_args
            if (
                arg_types
                and isinstance(arg_types[0], IntrinsicTypeExpr)
                and arg_types[0].category is IntrinsicCategory.COMPLEX
            ):
                int_args = [
                    CppFunctionCall(
                        name=runtime_name("REAL", int_width, real_width),
                        args=[lowered_args[0]],
                        is_intrinsic=True,
                    )
                ]
            if res_kw is not None:
                res_fn = CppFunctionCall(
                    name=int_cast_type_name(res_kw),
                    args=int_args,
                    is_intrinsic=True,
                )
            else:
                res_fn = CppFunctionCall(
                    name=runtime_name(fn_name, int_width, real_width),
                    args=int_args,
                    is_intrinsic=True,
                )
        elif fn_name in ("REAL", "FLOAT"):
            if res_kw is not None and not (
                arg_types
                and isinstance(arg_types[0], IntrinsicTypeExpr)
                and arg_types[0].category is IntrinsicCategory.COMPLEX
            ):
                res_fn = CppFunctionCall(
                    name=real_cast_type_name(res_kw),
                    args=lowered_args,
                    is_intrinsic=True,
                )
            else:
                op_tkey = _type_key_from_expr_type(arg_types[0] if arg_types else None, int_width, real_width)
                op_cpp_name = "int" if op_tkey == "int" else op_tkey
                cast_w = conversion_cast_width(fn_name, op_cpp_name, real_width)
                if cast_w is not None and not (
                    arg_types
                    and isinstance(arg_types[0], IntrinsicTypeExpr)
                    and arg_types[0].category is IntrinsicCategory.COMPLEX
                ):
                    res_fn = CppFunctionCall(
                        name=real_cast_type_name(cast_w),
                        args=lowered_args,
                        is_intrinsic=True,
                    )
                else:
                    res_fn = CppFunctionCall(
                        name=runtime_name(fn_name, int_width, real_width),
                        args=lowered_args,
                        is_intrinsic=True,
                    )
        elif fn_name in ("LEN", "LEN_TRIM", "ICHAR", "IACHAR", "FLOOR", "CEILING", "NINT"):
            iw = res_kw if res_kw is not None else int_width
            res_fn = CppFunctionCall(
                name=runtime_name(fn_name, iw, real_width),
                args=lowered_args,
                is_intrinsic=True,
            )
        elif fn_name == "RANK":
            iw = res_kw if res_kw is not None else int_width
            rank_call: CppExpression = CppFunctionCall(
                name=runtime_name(fn_name, iw, real_width),
                args=lowered_args,
                is_intrinsic=True,
            )
            res_fn = (
                CppStaticCast(target_type=default_int_type_name(iw), inner=rank_call)
                if iw != 4
                else rank_call
            )
        elif fn_name in OPERAND_KIND_INTRINSICS:
            if (
                fn_name in ("AND", "OR", "XOR")
                and isinstance(res_type, IntrinsicTypeExpr)
                and res_type.category is IntrinsicCategory.LOGICAL
                and len(lowered_args) == 2
            ):
                log_op = " && " if fn_name == "AND" else (" || " if fn_name == "OR" else " != ")
                lhs_b = CppFunctionCall(name="bool", args=[lowered_args[0]], is_intrinsic=True)
                rhs_b = CppFunctionCall(name="bool", args=[lowered_args[1]], is_intrinsic=True)
                res_fn = CppBinaryOp(left=lhs_b, op=log_op, right=rhs_b)
                if res_kw is not None and res_kw != 4:
                    res_fn = CppFunctionCall(
                        name=default_logical_type_name(res_kw),
                        args=[res_fn],
                        is_intrinsic=True,
                    )
            else:
                iw = _integer_operand_width(arg_types, int_width)
                res_fn = CppFunctionCall(
                    name=runtime_name(fn_name, iw, real_width),
                    args=lowered_args,
                    is_intrinsic=True,
                )
        else:
            rank_order = {"int": 1, "real": 2, "complex": 3, "char": 0}
            best_key: str | None = None
            best_rank: tuple[int, int] | None = None
            for at in arg_types:
                tkey = _type_key_from_expr_type(at, int_width, real_width)
                if tkey is None or not isinstance(at, IntrinsicTypeExpr):
                    continue
                if tkey == "int":
                    cls_key = "int"
                elif tkey.startswith("f2c_r"):
                    cls_key = "real"
                elif tkey.startswith("f2c_c"):
                    cls_key = "complex"
                else:
                    cls_key = "char"
                rank = (rank_order[cls_key], _explicit_kind_width(at) or 0)
                if best_rank is None or rank > best_rank:
                    best_rank, best_key = rank, tkey
            td_name = type_directed_runtime_name(fn_name, best_key) if best_key is not None else None
            synth_cname: str | None = None
            if isinstance(bound_node.records, tuple):
                _expr_arena = _get_arena()
                for _rec in bound_node.records:
                    if isinstance(_rec, PlanID) and _rec.family is PlanFamily.INTRINSIC_CALL:
                        _ic_plan = program.operation(_rec)
                        if isinstance(_ic_plan, IntrinsicCallPlan):
                            _active_vars = [
                                c.value for c in _ic_plan.variant.cases
                                if _expr_arena.satisfiable(_expr_arena.and_(c.guard, bound_node.source_guard)) is not Proof.NO
                            ]
                            _synth_targets = {
                                v.runtime_target for v in _active_vars
                                if v.runtime_target and "::" not in v.runtime_target
                            }
                            if len(_synth_targets) == 1:
                                synth_cname = next(iter(_synth_targets))
                                break
                    elif isinstance(_rec, ReferenceID):
                        _eid = guarded_case_value_or_none(
                            program.reference(_rec).targets,
                            bound_node.source_guard,
                            _expr_arena,
                        )
                        if (
                            _eid is not None
                            and _eid.kind is EntityKind.SYNTHETIC
                            and not program.entity(_eid).declarations
                        ):
                            _emitted = program.single_name_for(_eid).emitted_name
                            if _emitted and "::" not in _emitted:
                                synth_cname = _emitted
                                break
            ordered_entry = ORDERED_ARGUMENT_INTRINSICS.get(fn_name)
            opt_elems: list[CppExpression] | None = None
            if fn_name in ("MIN", "MAX") and optional_bindings is not None:
                has_opt_dummy = False
                opt_term_specs: list[tuple[NodeID, CppExpression, EntityID | None]] = []
                for nid_m, arg_m in zip(value_nodes, lowered_args):
                    m_eid: EntityID | None = None
                    bn_m = program.node(nid_m)
                    sp_m = bn_m.syntax.source.node_id.structural_path
                    if len(sp_m) > 1 and str(sp_m[1]) == "Identifier" and isinstance(bn_m.records, tuple):
                        ref_m = next((r for r in bn_m.records if isinstance(r, ReferenceID)), None)
                        if ref_m is not None:
                            cand_eid = guarded_case_value_or_none(program.reference(ref_m).targets, bound_node.source_guard)
                            if cand_eid is not None and (
                                cand_eid in optional_bindings.optional_ptr_names
                                or cand_eid in optional_bindings.optional_value_flags
                            ):
                                m_eid = cand_eid
                                has_opt_dummy = True
                    opt_term_specs.append((nid_m, arg_m, m_eid))
                if has_opt_dummy:
                    is_char_mm = best_key == "char" or (
                        isinstance(res_type, IntrinsicTypeExpr) and res_type.category is IntrinsicCategory.CHARACTER
                    )
                    if is_char_mm:
                        pair_elem_type = "std::string"
                        def_opt_expr: CppExpression = CppFunctionCall(name="std::string", args=[], is_intrinsic=True)
                    else:
                        from src.cpp_ir.cpp_types import CppFundamentalType
                        from src.cpp_ir.emitter import emit_type
                        mm_cpp_t = (
                            type_expr_to_cpp(res_type, int_width, real_width, program=program)
                            if res_type is not None
                            else CppFundamentalType(name=default_int_type_name(int_width), size=int_width)
                        )
                        pair_elem_type = emit_type(mm_cpp_t)
                        def_opt_expr = CppAggregateInit(type_name=pair_elem_type, elements=[])
                    opt_elems = []
                    for _nid_m, arg_m, m_eid in opt_term_specs:
                        val_m: CppExpression = (
                            CppFunctionCall(name=char_value_fn_name(), args=[arg_m], is_intrinsic=True)
                            if is_char_mm
                            else CppStaticCast(target_type=pair_elem_type, inner=arg_m)
                        )
                        if m_eid is None:
                            pres_m: CppExpression = CppLiteral(value="true", lit_type="LOGICAL")
                            guarded_val_m = val_m
                        elif m_eid in optional_bindings.optional_value_flags:
                            pres_m = CppVariableRef(name=optional_bindings.optional_value_flags[m_eid])
                            guarded_val_m = CppConditional(condition=pres_m, when_true=val_m, when_false=def_opt_expr)
                        else:
                            pres_m = CppFunctionCall(
                                name=runtime_name("PRESENT"),
                                args=[CppVariableRef(name=optional_bindings.optional_ptr_names[m_eid])],
                                is_intrinsic=True,
                            )
                            guarded_val_m = CppConditional(condition=pres_m, when_true=val_m, when_false=def_opt_expr)
                        opt_elems.append(
                            CppAggregateInit(
                                type_name=f"std::pair<bool, {pair_elem_type}>",
                                elements=[pres_m, guarded_val_m],
                            )
                        )

            if opt_elems is not None:
                res_fn = CppFunctionCall(
                    name=runtime_name(f"{fn_name}_OPTIONAL", int_width, real_width),
                    args=[CppInitializerList(elements=opt_elems)],
                    is_intrinsic=True,
                )
            elif ordered_entry is not None:
                res_fn = CppFunctionCall(
                    name=ordered_entry[0],
                    args=[CppAggregateInit(type_name=ordered_entry[1], elements=lowered_args)],
                    is_intrinsic=True,
                )
            else:
                cname = (
                    runtime_name("ATAN2", int_width, real_width)
                    if fn_name == "ATAN" and len(lowered_args) == 2
                    else (synth_cname or td_name or runtime_name(fn_name, int_width, real_width))
                )
                res_fn = CppFunctionCall(name=cname, args=lowered_args, is_intrinsic=True)
        if source_scalar_bool(syntax, "parenthesized", False):
            return CppParenExpr(inner=res_fn)
        return res_fn

    raise ValueError(f"unsupported expression syntax in M2 bound lowering: {tag!r}")


def lower_proc_target_expr(
    program: BoundProgram,
    target_nid: object,
    int_width: int,
    real_width: int,
    *,
    local_vars: Mapping[str, str] | None = None,
    optional_bindings: OptionalBindings | None = None,
    non_ptr_shadows: frozenset[str] = frozenset(),
) -> CppExpression:
    """Lower the RHS target of a procedure pointer assignment, ASSOCIATED target, or initializer."""
    from src.abi.call_lowering import intrinsic_procedure_address, named_procedure_address
    from src.abi.calling import param_void_ptr_name
    from src.abi.names import proc_address_fn_name
    from src.cpp_ir.expressions import CppAddrOf, CppReinterpretCast
    from src.cpp_ir.nodes import CppParam
    from src.hir.semantic_plans import LinkageKind, ProcedurePlan
    from src.hir.semantic_values import NodeID, ReferenceID

    assert isinstance(target_nid, NodeID)
    val_node = program.node(target_nid)
    val_syn = val_node.syntax.source
    val_st = val_syn.node_id.structural_path
    val_tag = str(val_st[1]) if len(val_st) > 1 else ""
    if val_tag == "FunctionCall" and (
        source_scalar_str(val_syn, "name") or source_scalar_str(val_syn, "base_name")
    ).strip().upper() == "NULL":
        return CppLiteral(value="nullptr")
    if val_tag == "Identifier":
        raw_rname = (source_scalar_str(val_syn, "name") or source_scalar_str(val_syn, "base_name")).strip()
        r_eid: EntityID | None = None
        if isinstance(val_node.records, tuple):
            ref_id = next((r for r in val_node.records if isinstance(r, ReferenceID)), None)
            if ref_id is not None and program.reference(ref_id).targets.cases:
                r_eid = guarded_case_value(program.reference(ref_id).targets, val_node.source_guard)
        r_role = None
        if r_eid is not None and program.has_entity(r_eid):
            r_decls = program.entity(r_eid).declarations
            if r_decls and r_decls[0].role.cases:
                r_role = guarded_case_value(r_decls[0].role, val_node.source_guard)
        if r_role and r_role.pointer:
            return lower_bound_expr(
                program, target_nid, int_width, real_width,
                local_vars=local_vars or None,
                optional_bindings=optional_bindings,
                non_ptr_shadows=non_ptr_shadows,
            )
        if r_role and r_role.intrinsic:
            intr_e = intrinsic_procedure_address(raw_rname, int_width, real_width, len_by_value=True)
            if intr_e is not None:
                return intr_e
        if r_role and r_role.dummy and r_eid is not None:
            r_np = program.single_name_for(r_eid)
            return CppVariableRef(name=param_void_ptr_name(CppParam(name=r_np.emitted_name, cpp_name=r_np.emitted_name)))
        matched_pplan: ProcedurePlan | None = None
        for _, op in program.operations:
            if not isinstance(op, ProcedurePlan):
                continue
            if r_eid is not None and op.procedure == r_eid:
                matched_pplan = op
                break
            if r_eid is None and program.has_entity(op.procedure):
                if program.single_name_for(op.procedure).emitted_name.lower() == raw_rname.lower() or (
                    op.fixed_abi_name.rstrip("_").lower() == raw_rname.lower()
                ):
                    matched_pplan = op
                    break
        if matched_pplan is None:
            for _, op in program.operations:
                if (
                    isinstance(op, ProcedurePlan)
                    and op.linkage is LinkageKind.BIND_C
                    and op.fixed_abi_name.lower() == raw_rname.lower()
                ):
                    matched_pplan = op
                    break
        if matched_pplan is not None:
            if matched_pplan.linkage is LinkageKind.INTERNAL:
                p_np = program.single_name_for(matched_pplan.procedure)
                return CppFunctionCall(
                    name=proc_address_fn_name(),
                    args=[CppVariableRef(name=p_np.emitted_name)],
                    is_intrinsic=True,
                )
            if matched_pplan.linkage is LinkageKind.BIND_C:
                return CppReinterpretCast(
                    target_type="void*",
                    inner=CppAddrOf(inner=CppVariableRef(name=matched_pplan.fixed_abi_name)),
                )
            if matched_pplan.module_name:
                proc_raw = source_scalar_str(
                    program.node(matched_pplan.procedure.declaration_node).syntax.source, "name"
                ).strip().lower() or raw_rname.lower()
                return named_procedure_address(proc_raw, matched_pplan.module_name)
            return CppReinterpretCast(
                target_type="void*",
                inner=CppAddrOf(inner=CppVariableRef(name=matched_pplan.fixed_abi_name)),
            )
        if raw_rname.upper() in ("ABS", "IABS", "DABS", "SIN", "COS", "TAN", "EXP", "SQRT", "LOG"):
            intr_fallback = intrinsic_procedure_address(raw_rname, int_width, real_width, len_by_value=True)
            if intr_fallback is not None:
                return intr_fallback
        r_np_fb = program.single_name_for(r_eid) if r_eid is not None and program.has_entity(r_eid) else None
        return named_procedure_address(raw_rname, r_np_fb.module_name if r_np_fb is not None else "")
    return lower_bound_expr(
        program, target_nid, int_width, real_width,
        local_vars=local_vars or None,
        optional_bindings=optional_bindings,
        non_ptr_shadows=non_ptr_shadows,
    )
