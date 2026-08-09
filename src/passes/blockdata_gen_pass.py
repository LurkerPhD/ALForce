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
                              fstring_type_name, hollerith_chars,
                              hollerith_type_name)
from src.cpp_ir.nodes import (
    CppFunction, CppVarDecl, CppExprStmt, CppIf,
)
from src.cpp_ir.expressions import (CppUnaryOp, CppBinaryOp, CppVariableRef,
                                    CppLiteral, CppReinterpretCast,
                                    CppStringLiteral, CppFunctionCall,
                                    CppExpression)


class BlockDataGenPass(Pass):
    """Generate BlockData constructor CppIR functions."""

    name = "blockdata-gen"
    description = "Generate BlockData constructor functions"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"blockdata_inits", "common_layouts"}
    produces: Set[str] = {"blockdata_constructors"}

    @staticmethod
    def _parse_var_name(var_name: str) -> tuple:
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
    def _dim_bounds(d) -> tuple:
        """Normalize a dimension entry to (lo, hi).

        Handles both ``[lo, hi]`` and bare-upper-bound ``[hi]`` forms
        (the latter appears in COMMON layout dimensions); non-numeric
        bounds fall back to (1, 1) so the extent degenerates to 1 element.
        """
        if len(d) >= 2:
            lo, hi = d[0], d[-1]
        elif len(d) == 1:
            lo, hi = 1, d[0]
        else:
            lo, hi = 1, 1
        if not isinstance(lo, (int, float)) or not isinstance(hi, (int, float)):
            return 1, 1
        return lo, hi

    @staticmethod
    def _element_offset(indices, dims, elem_size) -> int:
        """Compute byte offset in column-major order for a subscripted array element."""
        if not indices or not dims:
            return 0
        flat = 0
        stride = 1
        for k in range(len(indices)):
            lo, hi = BlockDataGenPass._dim_bounds(dims[k]) if k < len(dims) else (1, 1)
            extent = int(hi) - int(lo) + 1
            if extent < 1:
                extent = 1
            flat += (int(indices[k]) - int(lo)) * stride
            stride *= extent
        return flat * elem_size

    @staticmethod
    def _flat_element_offset(flat_idx, dims, elem_size) -> int:
        """Byte offset of the ``flat_idx``-th element of an array (column-major).

        Used for bare-array initializers (``DATA A /1,2,3/``): the values fill
        the array in Fortran column-major order, honoring each dimension's
        lower bound.
        """
        offset = 0
        stride = 1
        for k in range(len(dims or [])):
            lo, hi = BlockDataGenPass._dim_bounds(dims[k])
            extent = int(hi) - int(lo) + 1
            if extent < 1:
                extent = 1
            idx = int(lo) + (flat_idx % extent)
            flat_idx //= extent
            offset += (idx - int(lo)) * stride
            stride *= extent
        return offset * elem_size

    @staticmethod
    def _init_value_expr(val, cpp_type_str: str, is_char: bool) -> CppExpression:
        """Build the RHS CppExpression for one DATA initializer value.

        Hollerith literals (``4HEQSS``) are packed with the runtime helper
        ``f2c::hollerith<T>`` — the same mapping the expression lowering uses.
        """
        lit_type = getattr(val, 'lit_type', None)
        raw = getattr(val, 'value', val)
        if lit_type and str(lit_type).upper() == "HOLLERITH":
            chars = hollerith_chars(raw)
            if chars is not None:
                chars = chars.replace("\\", "\\\\").replace('"', '\\"')
                if is_char:
                    return CppStringLiteral(value=f'"{chars}"')
                return CppFunctionCall(
                    name=hollerith_type_name(cpp_type_str),
                    args=[CppStringLiteral(value=f'"{chars}"')])
        if is_char:
            return CppStringLiteral(value=BlockDataGenPass._fortran_char_to_cpp(raw))
        return CppLiteral(value=str(raw))

    @staticmethod
    def _constructor_name(bd: dict, index: int) -> str:
        """Unique per-unit constructor name.

        BLOCK DATA units are distinct Fortran program units, so each converted
        constructor must carry a distinct C++ symbol.  The unit's own name is
        the semantic authority (``HirUnit.name``); unnamed units fall back to
        their COMMON block name, then to a per-file ordinal.
        """
        for candidate in (bd.get("unit_name", ""), bd.get("common_name", "")):
            if re.match(r'^[a-zA-Z_]\w*$', candidate):
                return f"_f2c_blockdata_init_{candidate}"
        return f"_f2c_blockdata_init_{index}"

    @staticmethod
    def _group_units(inits) -> tuple:
        """Group init entries by (unit, common) key preserving source order."""
        unit_entries: Dict[tuple, list] = {}
        entry_order: List[tuple] = []
        for bd in inits:
            uname = bd.get("unit_name", "")
            key = ("unit", uname) if uname else ("common", bd.get("common_name", ""))
            if key not in unit_entries:
                unit_entries[key] = []
                entry_order.append(key)
            unit_entries[key].append(bd)
        return unit_entries, entry_order

    @staticmethod
    def _once_guard_body(init_stmts) -> list:
        """Wrap DATA init statements in a static one-shot guard body."""
        guard = "_f2c_comdata_init"
        return [
            CppVarDecl(name=guard, type=CppFundamentalType("bool", 1),
                       init="false", is_static=True),
            CppIf(cond_obj=CppUnaryOp(
                op="!", operand=CppVariableRef(name=guard)),
                then_body=init_stmts),
            CppExprStmt(expr_obj=CppBinaryOp(
                left=CppVariableRef(name=guard),
                op=" = ",
                right=CppLiteral(value="true"))),
        ]

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        inits = ctx.blockdata_inits or []
        layouts = ctx.common_layouts or {}
        constructors_by_file: Dict[str, list] = {}
        flags = TypeMappingFlags(int_width=ctx.int_width, real_width=ctx.real_width,
                                 compiler=ctx.fortran_compiler)

        # BlockDataPass emits one entry per COMMON block.  A single Fortran
        # BLOCK DATA unit initializing several COMMON blocks maps to ONE
        # constructor (the unit is a single program unit); unnamed units have
        # no shared name, so each COMMON entry stands alone.
        unit_entries, entry_order = self._group_units(inits)

        for key in entry_order:
            bd_list = unit_entries[key]
            init_stmts = []
            for bd in bd_list:
                init_stmts.extend(self._init_stmts_for_bd(bd, layouts, flags))

            if init_stmts:
                bd = bd_list[0]
                file_key = bd.get("source_file", "") or "_unknown_"
                bd_constructors = constructors_by_file.setdefault(file_key, [])
                bd_constructors.append(CppFunction(
                    name=self._constructor_name(bd, len(bd_constructors)),
                    return_type=CppFundamentalType("void", 0),
                    params=[],
                    body=self._once_guard_body(init_stmts),
                    comment="BLOCK DATA initialization",
                    is_constructor=True,
                ))

        ctx.blockdata_constructors = constructors_by_file
        return PassResult.success(input_data)

    def _init_stmts_for_bd(self, bd: dict, layouts: dict,
                           flags: TypeMappingFlags) -> list:
        """Build the write statements initializing one COMMON block."""
        cname = bd.get("common_name", "")
        vars_list = bd.get("vars", [])
        data_inits = bd.get("inits", {})

        if not data_inits or not cname:
            return []
        key = cname.lower() if cname else "_blank_"
        layout = layouts.get(key) or {}
        member_offsets, member_dims = self._bd_layout_view(layout)
        offsets, elem_sizes = self._bd_var_offsets(
            vars_list, member_offsets, flags)

        from src.cpp_ir.emitter import emit_abi_func_name
        cb_sym = emit_abi_func_name(cname)
        init_stmts = []
        for var_name, init_val in data_inits.items():
            init_stmts.extend(self._bd_emit_data_init(
                var_name, init_val, vars_list, offsets, elem_sizes,
                member_dims, cb_sym, flags))
        return init_stmts

    @staticmethod
    def _bd_layout_view(layout) -> tuple:
        """Member offsets/dims from the authoritative COMMON layout."""
        member_offsets = {}
        member_dims = {}
        for m in layout.get("members", []):
            member_offsets[m["name"].lower()] = m.get("offset", 0)
            member_dims[m["name"].lower()] = m.get("dimensions") or []
        return member_offsets, member_dims

    def _bd_var_offsets(self, vars_list, member_offsets, flags) -> tuple:
        """Per-variable byte offsets (layout or sequential fallback) + sizes."""
        offsets = {}
        elem_sizes = {}
        running = 0
        for vname, vtype, vdims in vars_list:
            elem_size = self._type_size(vtype, flags)
            elem_sizes[vname] = elem_size
            offsets[vname] = member_offsets.get(vname, running)
            if vdims:
                arr_size = 1
                for d in vdims:
                    if isinstance(d, list):
                        lo, hi = d[0], d[-1] if len(d) >= 2 else (1, d[0])
                        if isinstance(lo, (int, float)) \
                                and isinstance(hi, (int, float)):
                            arr_size *= (int(hi) - int(lo) + 1)
                    elif isinstance(d, (int, float)):
                        arr_size *= int(d)
                var_size = arr_size * elem_size
            else:
                var_size = elem_size
            running += var_size
        return offsets, elem_sizes

    def _bd_emit_data_init(self, var_name, init_val, vars_list, offsets,
                           elem_sizes, member_dims, cb_sym, flags) -> list:
        """Emit the write statements for one DATA variable's values."""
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
        # Dimensions are authoritative in the COMMON layout (the BLOCK DATA
        # unit's COMMON declaration may omit them, e.g. DIMENSION/type
        # declarations elsewhere in the unit).
        if base_name in member_dims:
            var_dims = member_dims[base_name]
        # Values: a single literal, or a list for array-valued initializers
        # (DATA A /1,2,3/ — one element per value).
        values = init_val if isinstance(init_val, list) else [init_val]
        # CHARACTER*N members take string-literal DATA values; decided from
        # the Fortran type string (the semantic authority), never from a
        # rendered C++ type name.
        is_char = BlockDataGenPass._is_char_ftype(vt)
        stmts = []
        for i, val in enumerate(values):
            if indices:
                # Explicitly subscripted target (e.g. A(2)): values fill the
                # successive array elements.
                element_offset = (self._element_offset(
                    indices, var_dims, elem_size)
                    + self._flat_element_offset(i, var_dims, elem_size))
            else:
                # Bare array name: expand element i in column-major order.
                element_offset = self._flat_element_offset(
                    i, var_dims, elem_size)
            total_offset = var_offset + element_offset
            stmts.append(CppExprStmt(expr_obj=CppBinaryOp(
                left=CppUnaryOp(op="*", operand=CppReinterpretCast(
                    target_type=f"{cpp_type_str}*",
                    inner=CppBinaryOp(
                        left=CppVariableRef(name=cb_sym),
                        op=" + ",
                        right=CppLiteral(value=str(total_offset))))),
                op=" = ",
                right=self._init_value_expr(val, cpp_type_str, is_char))))
        return stmts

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
    def _is_char_ftype(ftype: str) -> bool:
        """True when a Fortran type is CHARACTER with an explicit length.

        Mirrors the ``CHARACTER*N`` branch of ``_cpp_type`` so the two
        always agree.
        """
        return bool(re.match(r'CHARACTER\*\d+', (ftype or '').upper()))

    @staticmethod
    def _fortran_char_to_cpp(val: str) -> str:
        s = str(val)
        if (s.startswith("'") and s.endswith("'")) or (s.startswith('"') and s.endswith('"')):
            quote = s[0]
            s = s[1:-1]
            s = s.replace(quote * 2, quote)
        s = s.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{s}"'
