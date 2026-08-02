"""
BlockDataGenPass — generate BlockData constructor CppIR functions.

Reads ctx.blockdata_inits (from BlockDataPass) and produces
constructor functions stored in ctx.blockdata_constructors.
"""

from __future__ import annotations
import re

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.cpp_ir.cpp_types import CppFundamentalType
from src.type_mapping import (TypeMappingFlags, double_precision_size,
                              fstring_type_name, is_fstring_type_name)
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
    requires: Set[str] = {"blockdata_inits", "common_layouts"}
    produces: Set[str] = {"blockdata_constructors"}

    @staticmethod
    def _parse_var_name(var_name: str):
        """Parse 'skip(1, 1)' → ('skip', [1, 1]), or 'x' → ('x', [])."""
        m = re.match(r'^(\w[\w]*)\s*\((.*)\)\s*$', var_name.lower().strip())
        if m:
            base = m.group(1)
            raw_indices = m.group(2)
            indices = []
            for part in raw_indices.split(','):
                stripped = part.strip()
                if stripped.isdigit() or (stripped.startswith('-') and stripped[1:].isdigit()):
                    indices.append(int(stripped))
                else:
                    indices.append(0)
            return base, indices
        return var_name.lower().strip(), []

    @staticmethod
    def _element_offset(indices, dims, elem_size):
        """Compute byte offset in column-major order for a subscripted array element."""
        if not indices or not dims:
            return 0
        flat = 0
        stride = 1
        for k in range(len(indices)):
            lo = dims[k][0] if len(dims[k]) > 0 else 1
            hi = dims[k][-1] if len(dims[k]) >= 2 else lo
            if not isinstance(lo, (int, float)) or not isinstance(hi, (int, float)):
                lo, hi = 1, 0
            extent = int(hi) - int(lo) + 1
            if extent < 1:
                extent = 1
            flat += (int(indices[k]) - int(lo)) * stride
            stride *= extent
        return flat * elem_size

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        inits = ctx.blockdata_inits or []
        layouts = ctx.common_layouts or {}
        constructors_by_file: Dict[str, list] = {}
        flags = TypeMappingFlags(int_width=ctx.int_width, real_width=ctx.real_width,
                                 compiler=ctx.fortran_compiler)

        for bd in inits:
            cname = bd.get("common_name", "")
            vars_list = bd.get("vars", [])
            data_inits = bd.get("inits", {})

            if not data_inits or not cname:
                continue

            # Base byte offsets come from the authoritative COMMON layout
            # (CommonLayoutPass) — already int/real-width aware and aligned
            # with the F2C_COMMON bindings emitted for the consumers.
            # Fall back to sequential accumulation when the layout is absent.
            key = cname.lower() if cname else "_blank_"
            layout = layouts.get(key) or {}
            member_offsets = {}
            for m in layout.get("members", []):
                member_offsets[m["name"].lower()] = m.get("offset", 0)

            offsets = {}
            elem_sizes = {}
            running = 0
            for vname, vtype, vdims in vars_list:
                elem_size = self._type_size(vtype, flags)
                elem_sizes[vname] = elem_size
                if vname in member_offsets:
                    offsets[vname] = member_offsets[vname]
                else:
                    offsets[vname] = running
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
                running += var_size

            from src.cpp_ir.emitter import emit_abi_func_name
            cb_sym = emit_abi_func_name(cname)
            init_stmts = []
            for var_name, init_val in data_inits.items():
                base_name, indices = self._parse_var_name(var_name)
                var_offset = offsets.get(base_name, 0)
                cpp_type_str = "f2c_integer"
                var_dims = None
                elem_size = flags.int_width
                for vn, vt, vd in vars_list:
                    if vn == base_name:
                        cpp_type_str = self._cpp_type(vt)
                        elem_size = elem_sizes.get(vn, self._type_size(vt, flags))
                        var_dims = vd
                        break
                element_offset = self._element_offset(indices, var_dims, elem_size)
                total_offset = var_offset + element_offset
                is_char = is_fstring_type_name(cpp_type_str)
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
                                right=CppLiteral(value=str(total_offset))))),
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

                constructors_by_file.setdefault(bd.get("source_file", "") or "_unknown_", []).append(
                    CppFunction(
                        name="_f2c_blockdata_init",
                        return_type=CppFundamentalType("void", 0),
                        params=[],
                        body=body,
                        comment="BLOCK DATA initialization",
                        is_constructor=True,
                    ))

        ctx.blockdata_constructors = constructors_by_file
        return PassResult.success(input_data)

    @staticmethod
    def _type_size(ftype: str, flags: TypeMappingFlags = None) -> int:
        flags = flags or TypeMappingFlags()
        upper = ftype.upper()
        if upper in ("INTEGER", "LOGICAL"):
            return flags.int_width
        if upper in ("REAL",):
            return flags.real_width
        if upper in ("DOUBLE PRECISION", "DOUBLE"):
            return double_precision_size(flags)
        if upper in ("COMPLEX",):
            return flags.real_width * 2
        m = re.match(r'(CHARACTER|INTEGER|REAL|COMPLEX|LOGICAL)\*(\d+)', upper)
        if m:
            return int(m.group(2))
        if upper == "CHARACTER":
            return 1
        return flags.int_width

    @staticmethod
    def _cpp_type(ftype: str) -> str:
        upper = ftype.upper()
        if upper == "INTEGER": return "f2c_integer"
        if upper == "REAL": return "f2c_real"
        if upper in ("DOUBLE PRECISION", "DOUBLE"): return "f2c_double"
        if upper == "COMPLEX": return "f2c_complex"
        if upper == "LOGICAL": return "f2c_logical"
        m = re.match(r'CHARACTER\*(\d+)', upper)
        if m:
            return fstring_type_name(int(m.group(1)))
        m = re.match(r'(INTEGER|REAL|COMPLEX|LOGICAL)\*(\d+)', upper)
        if m:
            sz = int(m.group(2))
            base = m.group(1)
            if base == "INTEGER":
                return {1: 'f2c_i1', 2: 'f2c_i2', 4: 'f2c_i4', 8: 'f2c_i8'}.get(sz, 'f2c_integer')
            if base == "REAL":
                return {4: 'f2c_r4', 8: 'f2c_r8'}.get(sz, 'f2c_real')
            if base == "COMPLEX":
                return 'f2c_complex' if sz == 8 else 'f2c_dcomplex'
            return 'f2c_logical'
        return "f2c_integer"

    @staticmethod
    def _fortran_char_to_cpp(val: str) -> str:
        s = str(val)
        if (s.startswith("'") and s.endswith("'")) or (s.startswith('"') and s.endswith('"')):
            quote = s[0]
            s = s[1:-1]
            s = s.replace(quote * 2, quote)
        s = s.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{s}"'
