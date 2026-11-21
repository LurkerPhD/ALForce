"""Post-seal expression lowering from BoundProgram + SourceNode into CppExpression."""

from __future__ import annotations

from src.abi.names import default_int_type_name, default_logical_type_name
from src.cpp_ir.expressions import (
    CppBinaryOp,
    CppExpression,
    CppFunctionCall,
    CppLiteral,
    CppParenExpr,
    CppStringLiteral,
    CppUnaryOp,
    CppVariableRef,
)
from src.hir.bound_program import BoundProgram
from src.hir.semantic_builder import source_scalar_bool, source_scalar_str, source_single_field
from src.hir.semantic_values import (
    EntityID,
    NodeID,
    ReferenceID,
)
from src.hir.source_model import (
    SourceChild,
    SourceLiteralKindForm,
    SourceLiteralKindSite,
    SourceLiteralKindSyntax,
    SourceScalarValue,
)
from src.intrinsics import runtime_name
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


def _format_real_value(raw: object, kind_width: int) -> str:
    text = str(raw).replace("d", "e").replace("D", "E")
    if "." not in text and "e" not in text.lower():
        text = f"{text}.0"
    if kind_width <= 4 and not text.lower().endswith("f"):
        return f"{text}f"
    return text


def _lower_literal_node(
    raw_value: object,
    lit_type: str,
    kind_syn: object,
    real_width: int,
) -> CppExpression:
    kw: int | None = None
    if (
        isinstance(kind_syn, SourceLiteralKindSyntax)
        and kind_syn.form is SourceLiteralKindForm.NUMERIC
        and kind_syn.site is SourceLiteralKindSite.SUFFIX
    ):
        kw = int(kind_syn.spelling[1:])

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
        return CppLiteral(value=_format_real_value(raw_value, 8), lit_type="DOUBLE")

    if lit_type in ("CHARACTER", "STRING"):
        cpp_value = literal_to_cpp("CHARACTER", raw_value)
        if cpp_value is None:
            raise ValueError(f"cannot lower CHARACTER literal value {raw_value!r}")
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
    return CppLiteral(value=str(raw_value), lit_type="INTEGER")


def lower_bound_expr(
    program: BoundProgram,
    node_id: NodeID,
    int_width: int,
    real_width: int,
) -> CppExpression:
    """Lower a sealed BoundNode expression/designator into a CppExpression."""
    _ = int_width
    bound_node = program.node(node_id)
    syntax = bound_node.syntax.source
    st = syntax.node_id.structural_path
    tag = str(st[1]) if len(st) > 1 else ""

    if tag == "Identifier":
        ref_id = next(
            (rec for rec in bound_node.records if isinstance(rec, ReferenceID)),
            None,
        ) if isinstance(bound_node.records, tuple) else None
        if ref_id is None:
            raise ValueError(f"identifier node missing ReferenceID: {node_id}")
        bref = program.reference(ref_id)
        target_eid: EntityID = bref.targets.cases[0].value
        safe_name = program.names_for(target_eid)[0].emitted_name
        raw_name = source_scalar_str(syntax, "name") or source_scalar_str(syntax, "base_name") or safe_name
        return CppVariableRef(name=raw_name, safe_name=safe_name)

    if tag == "Literal":
        val_item = source_single_field(syntax, "value")
        raw_val = val_item.value if isinstance(val_item, SourceScalarValue) else 0
        lit_type = source_scalar_str(syntax, "lit_type").strip().upper()
        kind_syn = source_single_field(syntax, "kind_syntax")
        expr = _lower_literal_node(raw_val, lit_type, kind_syn, real_width)
        if source_scalar_bool(syntax, "parenthesized", False):
            return CppParenExpr(inner=expr)
        return expr

    if tag == "UnaryOp":
        op = source_scalar_str(syntax, "op").strip().upper()
        cpp_op = _UNARY_OP_MAP[op]
        op_child = source_single_field(syntax, "operand")
        assert isinstance(op_child, SourceChild)
        inner = lower_bound_expr(program, op_child.node_id, int_width, real_width)
        res: CppExpression = CppUnaryOp(op=cpp_op, operand=inner)
        if source_scalar_bool(syntax, "parenthesized", False):
            return CppParenExpr(inner=res)
        return res

    if tag == "BinaryOp":
        op = source_scalar_str(syntax, "op").strip().upper()
        lc = source_single_field(syntax, "left")
        rc = source_single_field(syntax, "right")
        assert isinstance(lc, SourceChild) and isinstance(rc, SourceChild)
        left = lower_bound_expr(program, lc.node_id, int_width, real_width)
        right = lower_bound_expr(program, rc.node_id, int_width, real_width)
        if op == "**":
            res_b: CppExpression = CppFunctionCall(
                name=runtime_name("pow"),
                args=[left, right],
                is_intrinsic=True,
            )
        elif op in (".EQV.", ".NEQV."):
            bool_op = " == " if op == ".EQV." else " != "
            lhs_b = CppFunctionCall(name="bool", args=[left], is_intrinsic=True)
            rhs_b = CppFunctionCall(name="bool", args=[right], is_intrinsic=True)
            res_b = CppBinaryOp(left=lhs_b, op=bool_op, right=rhs_b)
        else:
            res_b = CppBinaryOp(left=left, op=_BINARY_OP_MAP[op], right=right)
        if source_scalar_bool(syntax, "parenthesized", False):
            return CppParenExpr(inner=res_b)
        return res_b

    raise ValueError(f"unsupported expression syntax in M2 bound lowering: {tag!r}")
