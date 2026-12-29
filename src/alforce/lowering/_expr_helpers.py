"""Shared scalar/literal/width helpers for bound_expr lowering."""

from __future__ import annotations

from collections.abc import Sequence
from contextvars import ContextVar
from decimal import Decimal
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from alforce.hir.semantic_plans import NamePlan

from alforce.abi.names import (
    complex_ctor_name,
    default_int_type_name,
    default_logical_type_name,
    default_real_type_name,
)
from alforce.cpp_ir.expressions import (
    CppAggregateInit,
    CppBinaryOp,
    CppExpression,
    CppFunctionCall,
    CppLiteral,
    CppParenExpr,
    CppStaticCast,
    CppStringLiteral,
    CppUnaryOp,
)
from alforce.hir.bound_program import BoundProgram
from alforce.hir.guards import GuardArena, Proof
from alforce.hir.semantic_builder import (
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
    ReferenceID,
    ScalarConstValue,
    SemanticConstValue,
    TypeExpr,
)
from alforce.hir.source_model import (
    ActualKeywordToken,
    SourceActual,
    SourceChild,
    SourceNode,
    SourceSequenceValue,
)
from alforce.intrinsics import runtime_name
from alforce.kind_defaults import X87_LDBL_MAX
from alforce.lowering.bound_array import (
    const_array_to_cpp,
    explicit_kind_width,
)
from alforce.type_mapping import literal_to_cpp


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
    "SQRT", "EXP", "LOG", "LOG10", "SIN", "COS", "TAN", "COTAN", "ASIN", "ACOS", "ATAN",
    "ATAN2", "SINH", "COSH", "TANH",
})


def _format_real_value(raw: object, kind_width: int) -> str:
    text = str(raw).replace("d", "e").replace("D", "E")
    if "." not in text and "e" not in text.lower():
        text = f"{text}.0"
    if kind_width <= 4 and not text.lower().endswith("f"):
        return f"{text}f"
    if kind_width >= 16 and not text.lower().endswith(("l", "f")):
        return f"{text}L"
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
        return (
            expr.name in ("std::string", runtime_name("ADJUSTL"), runtime_name("ADJUSTR"))
            or expr.name.endswith(
                ("::trim", "::repeat", "::char_", "::achar", "char_", "achar")
            )
        )
    return False


def lower_hollerith_expr(
    raw_val: object,
    target_cpp_type: str | None = None,
) -> CppExpression:
    """Lower a Hollerith literal value to a string literal or ``f2c::hollerith<T>``."""
    from alforce.type_mapping import hollerith_chars, hollerith_type_name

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
        cpp_value = literal_to_cpp("CHARACTER", raw_value)
        if cpp_value is None:
            raise ValueError(f"cannot lower CHARACTER literal value {raw_value!r}")
        lit_node = CppStringLiteral(value=cpp_value)
        if lit_node.has_embedded_nul():
            return CppFunctionCall(
                name="std::string",
                args=[lit_node, CppLiteral(value=str(lit_node.byte_length()))],
                is_intrinsic=True,
            )
        return lit_node

    if lit_type == "REAL":
        width = kw if kw is not None else real_width
        return CppLiteral(value=_format_real_value(raw_value, width), lit_type="REAL")

    if kw is not None:
        if (
            kw >= 16
            and isinstance(raw_value, int)
            and not isinstance(raw_value, bool)
            and not -(1 << 63) <= raw_value < (1 << 63)
        ):
            # A 128-bit INTEGER literal beyond the signed 64-bit range has no
            # C++ integer-literal spelling of its own: a bare decimal is rejected
            # ("integer constant is too large for its type"), fatal under
            # ``-Werror``, and C++ has no ``__int128`` literal.  Rebuild the
            # value from two 64-bit words, ``high * 2**64 + low``, with ``high``
            # the signed arithmetic-shift word (always in ``long long`` range)
            # and ``low`` the unsigned 64-bit word.  ``2**64`` is not itself a
            # ``long long`` literal, so it is formed as ``f2c_i16(1) << 64``
            # (a positive shift, no UB); multiplication carries the sign, so no
            # negative value is shifted.  ``long long``'s minimum magnitude has
            # no positive literal either, so it is spelled as ``-MAX - 1``.
            low = raw_value & ((1 << 64) - 1)
            high = raw_value >> 64
            if high == -(1 << 63):
                high_text = "(-9223372036854775807LL - 1LL)"
            else:
                high_text = f"{high}LL"
            int16 = default_int_type_name(kw)
            return CppParenExpr(
                inner=CppBinaryOp(
                    op=" + ",
                    left=CppBinaryOp(
                        op=" * ",
                        left=CppLiteral(
                            value=f"{int16}({high_text})",
                            lit_type="INTEGER",
                            explicit_type=True,
                        ),
                        right=CppParenExpr(
                            inner=CppBinaryOp(
                                op=" << ",
                                left=CppLiteral(
                                    value=f"{int16}(1)",
                                    lit_type="INTEGER",
                                    explicit_type=True,
                                ),
                                right=CppLiteral(value="64", lit_type="INTEGER"),
                            )
                        ),
                    ),
                    right=CppLiteral(
                        value=f"{int16}({low}ULL)",
                        lit_type="INTEGER",
                        explicit_type=True,
                    ),
                ),
            )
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
    if isinstance(val, Decimal):
        w_dec = kw if kw is not None else 16
        if w_dec >= 16 and abs(val) > X87_LDBL_MAX:
            huge_call = CppFunctionCall(
                name=runtime_name("HUGE"),
                args=[
                    CppStaticCast(
                        target_type=default_real_type_name(w_dec),
                        inner=CppLiteral(value="0", lit_type="INTEGER"),
                    )
                ],
                is_intrinsic=True,
            )
            return CppUnaryOp(op="-", operand=huge_call) if val < 0 else huge_call
        return _lower_literal_node(str(val), "REAL", w_dec, real_width)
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


_LOCAL_MPA_ENABLED: ContextVar[bool] = ContextVar("_LOCAL_MPA_ENABLED", default=True)


def local_mod_param_array_eids(program: BoundProgram) -> frozenset[EntityID]:
    """Return module PARAMETER array EntityIDs never referenced from another file."""
    if not _LOCAL_MPA_ENABLED.get():
        return frozenset()

    def _compute() -> frozenset[EntityID]:
        from alforce.hir.semantic_plans import ShapeSpec
        from alforce.hir.semantic_values import ScopeKind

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
        return frozenset(candidates.keys())

    return program.cached_analysis("local_mod_param_array_eids", _compute)


def resolve_module_or_local_mpa_name(
    program: BoundProgram,
    eid: EntityID,
    np: NamePlan,
) -> tuple[str, str, bool]:
    """Return ``(safe_name, effective_module_name, is_local_mpa)`` for an entity reference.

    A single-TU module PARAMETER array (in ``local_mod_param_array_eids``) is
    emitted at file scope as a bare ``static`` global rather than under
    ``F2C_ABI_MODULE(mod, name)``.  Its ``NamePlan.emitted_name`` is the raw
    module ABI spelling (un-escaped by ``NameExportPlanPass``), so every
    reference site must route its file-scope spelling through
    ``DEFAULT_TARGET.global_var_symbol(name, "")`` — the exact same authority
    ``_emit_global_var`` uses for the definition.
    """
    is_local_mpa = bool(np.module_name) and eid in local_mod_param_array_eids(program)
    if is_local_mpa:
        from alforce.abi.target import DEFAULT_TARGET

        return DEFAULT_TARGET.global_var_symbol(np.emitted_name, ""), "", True
    return np.emitted_name, np.module_name, False


def _coalesce_int_width_cases(
    arena: GuardArena,
    cases: list[tuple[GuardID, int | None]],
) -> list[tuple[GuardID, int | None]]:
    """Coalesce (guard, int_width) pairs that have the same width."""
    if len(cases) <= 1:
        return cases
    groups: dict[int | None, list[GuardID]] = {}
    for g, kw in cases:
        groups.setdefault(kw, []).append(g)
    if len(groups) == len(cases):
        return cases
    return [
        (gs[0] if len(gs) == 1 else arena.or_(*gs), kw)
        for kw, gs in groups.items()
    ]


def _guarded_int_widths(
    program: BoundProgram,
    node_id: NodeID,
    int_width: int,
    arena: GuardArena,
    depth: int = 0,
    active_guard: GuardID | None = None,
) -> list[tuple[GuardID, int | None]]:
    """Collect active (guard, int_kind_width) pairs, recovering multi-arm ReferenceID types."""
    bnode = program.node(node_id)
    gv = program.expr_guarded_type(node_id)
    live_cases: list[tuple[GuardID, TypeExpr]] = []
    if gv is not None:
        for c in gv.cases:
            ag = arena.and_(active_guard, c.guard) if active_guard is not None else c.guard
            if arena.satisfiable(ag) is not Proof.NO:
                live_cases.append((ag, c.value))
    if isinstance(bnode.records, tuple):
        for rec_id in bnode.records:
            if isinstance(rec_id, ReferenceID):
                ref_gv = program.reference(rec_id).value_type
                ref_live: list[tuple[GuardID, TypeExpr]] = []
                for c in ref_gv.cases:
                    ag = arena.and_(active_guard, c.guard) if active_guard is not None else c.guard
                    if arena.satisfiable(ag) is not Proof.NO:
                        ref_live.append((ag, c.value))
                # The reference table is the authority for a name's type: the
                # expression fact for a name is a single representative
                # snapshot and cannot express one kind per preprocessor arm,
                # while `BoundReference.value_type` carries every arm.  Use the
                # reference whenever it has a live arm under the active guard;
                # counting arms would let a collapsed snapshot outvote a
                # narrowed (single-arm) reference and type the expression with
                # the wrong arm's kind.
                if ref_live:
                    live_cases = ref_live
                break
    if len(live_cases) <= 1 and depth < 4:
        sn = bnode.syntax.source
        st = sn.node_id.structural_path
        tag = str(st[1]) if len(st) > 1 else ""
        # An intrinsic arithmetic result's kind is the promoted operand kind
        # (F2018 10.1.5.2.2) — the operands are the authority for this node's
        # width too, including under an active guard that has narrowed every
        # operand to a single arm.  A defined operator's result kind, though,
        # is its function's result type, not its operands' (and a derived-type
        # operand carries no integer width at all), so the node's own type
        # must be an intrinsic INTEGER before the operands are consulted.
        own_is_int = (
            len(live_cases) == 1
            and isinstance(live_cases[0][1], IntrinsicTypeExpr)
            and live_cases[0][1].category is IntrinsicCategory.INTEGER
        )
        if own_is_int and tag == "UnaryOp":
            op = source_scalar_str(sn, "op").strip().upper()
            ch = source_single_field(sn, "operand")
            if op in ("+", "-") and isinstance(ch, SourceChild):
                cw = _guarded_int_widths(
                    program, ch.node_id, int_width, arena, depth + 1, active_guard=active_guard
                )
                if cw and all(w is not None for _g, w in cw):
                    return cw
        elif own_is_int and tag == "BinaryOp":
            op = source_scalar_str(sn, "op").strip().upper()
            lc = source_single_field(sn, "left")
            rc = source_single_field(sn, "right")
            if op in ("+", "-", "*", "/") and isinstance(lc, SourceChild) and isinstance(rc, SourceChild):
                lw = _guarded_int_widths(
                    program, lc.node_id, int_width, arena, depth + 1, active_guard=active_guard
                )
                rw = _guarded_int_widths(
                    program, rc.node_id, int_width, arena, depth + 1, active_guard=active_guard
                )
                if (lw and rw
                        and all(w is not None for _g, w in lw)
                        and all(w is not None for _g, w in rw)):
                    combined: list[tuple[GuardID, int | None]] = []
                    for g1, w1 in lw:
                        for g2, w2 in rw:
                            ag = arena.and_(g1, g2)
                            if arena.satisfiable(ag) is Proof.NO:
                                continue
                            w = max(w1, w2) if (w1 is not None and w2 is not None) else None
                            combined.append((ag, w))
                    if combined:
                        return _coalesce_int_width_cases(arena, combined)
    raw = [
        (
            g,
            (explicit_kind_width(val) or int_width)
            if isinstance(val, IntrinsicTypeExpr) and val.category is IntrinsicCategory.INTEGER
            else None,
        )
        for g, val in live_cases
    ]
    return _coalesce_int_width_cases(arena, raw)


def _narrow_int_cases(
    program: BoundProgram,
    node_id: NodeID,
    int_width: int,
    arena: GuardArena,
    active_guard: GuardID | None = None,
) -> tuple[list[tuple[GuardID, int | None]], GuardID] | None:
    """Return (coalesced (guard, width) cases, domain) when any active arm needs int8/int16 narrowing."""
    gv = program.expr_guarded_type(node_id)
    if gv is None or not gv.cases:
        return None
    cases = _guarded_int_widths(
        program, node_id, int_width, arena, active_guard=active_guard
    )
    if not cases or not any(kw in (1, 2) for _, kw in cases):
        return None
    eff_domain = active_guard if active_guard is not None else gv.domain
    return cases, eff_domain


