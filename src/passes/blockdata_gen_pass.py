"""
BlockDataGenPass — generate BlockData constructor CppIR functions.

Reads ctx.blockdata_inits (from BlockDataPass) and produces
constructor functions stored in ctx.blockdata_constructors.
"""

from __future__ import annotations

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.cpp_ir.cpp_types import CppFundamentalType
from src.cpp_ir.nodes import (
    CppFunction, CppVarDecl, CppExprStmt, CppIf,
)
from src.cpp_ir.expressions import CppUnaryOp, CppBinaryOp, CppVariableRef, CppLiteral, CppReinterpretCast, CppStringLiteral


class BlockDataGenPass(Pass):
    """Generate BlockData constructor CppIR functions."""

    name = "blockdata-gen"
    description = "Generate BlockData constructor functions"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"blockdata_inits"}
    produces: Set[str] = {"blockdata_constructors"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        inits = ctx.blockdata_inits or []
        constructors = []

        for bd in inits:
            cname = bd.get("common_name", "")
            vars_list = bd.get("vars", [])
            data_inits = bd.get("inits", {})

            if not data_inits or not cname:
                continue

            # Compute offsets
            offsets = {}
            offset = 0
            for vname, vtype, vdims in vars_list:
                elem_size = self._type_size(vtype)
                if vdims:
                    arr_size = 1
                    for d in vdims:
                        if isinstance(d, list):
                            lo, hi = d[0], d[-1] if len(d) >= 2 else (1, d[0])
                            if isinstance(lo, (int, float)) and isinstance(hi, (int, float)):
                                arr_size *= (int(hi) - int(lo) + 1)
                        elif isinstance(d, (int, float)):
                            arr_size *= int(d)
                    var_size = arr_size * elem_size
                else:
                    var_size = elem_size
                offsets[vname] = offset
                offset += var_size

            from src.cpp_ir.emitter import emit_abi_func_name
            cb_sym = emit_abi_func_name(cname)
            init_stmts = []
            for var_name, init_val in data_inits.items():
                var_offset = offsets.get(var_name.lower(), 0)
                cpp_type_str = "f2c_integer"
                for vn, vt, _ in vars_list:
                    if vn == var_name.lower():
                        cpp_type_str = self._cpp_type(vt)
                        break
                is_char = cpp_type_str.startswith("f2c::fstring")
                if is_char:
                    right_expr = CppStringLiteral(value=self._fortran_char_to_cpp(init_val))
                else:
                    right_expr = CppLiteral(value=str(init_val))
                init_stmts.append(
                    CppExprStmt(expr_obj=CppBinaryOp(
                        left=CppUnaryOp(op="*", operand=CppReinterpretCast(
                            target_type=f"{cpp_type_str}*",
                            inner=CppBinaryOp(
                                left=CppVariableRef(name=cb_sym),
                                op=" + ",
                                right=CppLiteral(value=str(var_offset))))),
                        op=" = ",
                        right=right_expr))
                )

            if init_stmts:
                guard = "_f2c_comdata_init"
                body = [CppVarDecl(name=guard, type=CppFundamentalType("bool", 1),
                                    init="false", is_static=True)]
                body.append(CppIf(cond_obj=CppUnaryOp(
                    op="!", operand=CppVariableRef(name=guard)),
                    then_body=init_stmts))
                body.append(CppExprStmt(expr_obj=CppBinaryOp(
                    left=CppVariableRef(name=guard),
                    op=" = ",
                    right=CppLiteral(value="true"))))

                constructors.append(CppFunction(
                    name="_f2c_blockdata_init",
                    return_type=CppFundamentalType("void", 0),
                    params=[],
                    body=body,
                    comment="BLOCK DATA initialization",
                    is_constructor=True,
                ))

        ctx.blockdata_constructors = constructors
        return PassResult.success(input_data)

    @staticmethod
    def _type_size(ftype: str) -> int:
        if ftype in ("INTEGER", "LOGICAL"): return 4
        if ftype in ("REAL",): return 4
        if ftype in ("DOUBLE PRECISION",): return 8
        if ftype in ("COMPLEX",): return 8
        if ftype.startswith("CHARACTER*"):
            return int(ftype.split("*")[1])
        return 4

    @staticmethod
    def _cpp_type(ftype: str) -> str:
        if ftype == "INTEGER": return "f2c_integer"
        if ftype == "REAL": return "f2c_real"
        if ftype in ("DOUBLE PRECISION",): return "f2c_double"
        if ftype == "COMPLEX": return "f2c_complex"
        if ftype == "LOGICAL": return "f2c_logical"
        if ftype.startswith("CHARACTER*"):
            return f"f2c::fstring<{ftype.split('*')[1]}>"

    @staticmethod
    def _fortran_char_to_cpp(val: str) -> str:
        s = str(val)
        if (s.startswith("'") and s.endswith("'")) or (s.startswith('"') and s.endswith('"')):
            quote = s[0]
            s = s[1:-1]
            s = s.replace(quote * 2, quote)
        s = s.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{s}"'
