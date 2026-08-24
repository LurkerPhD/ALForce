"""
BLOCK DATA → CppIR constructor-statement construction
(extracted from ``BlockDataGenPass`` — audit B2).

Builds the CppIR statements that initialize one COMMON block from its
BLOCK DATA entries.  Pure functions: everything comes in via arguments.
The pass keeps grouping / naming / orchestration.
"""

from __future__ import annotations
import re
from typing import Dict

from src.cpp_ir.nodes import (
    CppVarDecl, CppExprStmt, CppIf, CppFunction,
)
from src.cpp_ir.expressions import (
    CppExpression, CppStringLiteral, CppFunctionCall,
    CppUnaryOp, CppBinaryOp, CppVariableRef, CppLiteral,
    CppReinterpretCast,
)
from src.cpp_ir.cpp_types import CppFundamentalType
from src.cpp_ir.emitter import emit_abi_func_name
from src.abi.names import (F2C_INTEGER_CTOR, F2C_REAL_CTOR,
                       F2C_DOUBLE_CTOR, F2C_LOGICAL_CTOR,
                       complex_ctor_name)
from src.type_mapping import (
    TypeMappingFlags, hollerith_chars, hollerith_type_name,
    fstring_type_name, double_precision_size,
)


def parse_var_name(var_name: str) -> tuple:
    """Parse 'skip(1, 1)' → ('skip', [1, 1]), or 'x' → ('x', [])."""
    m = re.match(r'^(\w[\w]*)\s*\((.*)\)\s*$', var_name.lower().strip())
    if not m:
        return var_name.strip().lower(), []
    base = m.group(1).lower()
    raw_indices = m.group(2)
    indices = []
    for part in raw_indices.split(','):
        stripped = part.strip()
        if stripped.isdigit() or (stripped.startswith('-') and stripped[1:].isdigit()):
            indices.append(int(stripped))
        else:
            indices.append(0)
    return base, indices


def dim_bounds(d) -> tuple:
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


def element_offset(indices, dims, elem_size: int) -> int:
    """Compute byte offset in column-major order for a subscripted array element."""
    if not indices or not dims:
        return 0
    flat = 0
    stride = 1
    for k in range(len(indices)):
        lo, hi = dim_bounds(dims[k]) if k < len(dims) else (1, 1)
        extent = int(hi) - int(lo) + 1
        if extent < 1:
            extent = 1
        flat += (int(indices[k]) - int(lo)) * stride
        stride *= extent
    return flat * elem_size


def flat_element_offset(flat_idx: int, dims, elem_size: int) -> int:
    """Byte offset of element ``flat_idx`` (0-based) in column-major order."""
    offset = 0
    stride = 1
    for k in range(len(dims or [])):
        lo, hi = dim_bounds(dims[k])
        extent = int(hi) - int(lo) + 1
        if extent < 1:
            extent = 1
        idx = int(lo) + (flat_idx % extent)
        flat_idx //= extent
        offset += (idx - int(lo)) * stride
        stride *= extent
    return offset * elem_size


def init_value_expr(val, cpp_type_str: str, is_char: bool) -> CppExpression:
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
        return CppStringLiteral(value=fortran_char_to_cpp(raw))
    return CppLiteral(value=str(raw))


def build_once_guard_body(init_stmts: list) -> list:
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


def build_blockdata_init_stmts(bd: dict, layouts: dict,
                               flags: TypeMappingFlags) -> list:
    """Build the write statements initializing one COMMON block."""
    cname = bd.get("common_name", "")
    vars_list = bd.get("vars", [])
    data_inits = bd.get("inits", {})
    target_types = bd.get("target_types", {})

    if not data_inits or not cname:
        return []
    key = cname.lower() if cname else "_blank_"
    layout = layouts.get(key) or {}
    member_offsets, member_dims = bd_layout_view(layout)
    offsets, elem_sizes = bd_var_offsets(vars_list, member_offsets, flags)

    cb_sym = emit_abi_func_name(cname)
    init_stmts = []
    for var_name, init_val in data_inits.items():
        init_stmts.extend(bd_emit_data_init(
            var_name, init_val, vars_list, offsets, elem_sizes,
            member_dims, cb_sym, flags, target_types))
    return init_stmts


def build_blockdata_constructor(name: str, init_stmts: list) -> CppFunction:
    """Wrap BLOCK DATA init statements in a constructor ``CppFunction``.

    Pure function: the pass provides the per-unit name and the already-built
    init statements; this is the single place the constructor ``CppFunction``
    node is constructed (audit P1-1 — CppIR construction lives in cpp_ir/).
    """
    return CppFunction(
        name=name,
        return_type=CppFundamentalType("void", 0),
        params=[],
        body=build_once_guard_body(init_stmts),
        comment="BLOCK DATA initialization",
        is_constructor=True,
    )


def bd_layout_view(layout) -> tuple:
    """Member offsets/dims from the authoritative COMMON layout."""
    member_offsets = {}
    member_dims = {}
    for m in layout.get("members", []):
        member_offsets[m["name"].lower()] = m.get("offset", 0)
        member_dims[m["name"].lower()] = m.get("dimensions") or []
    return member_offsets, member_dims


def bd_var_offsets(vars_list, member_offsets, flags) -> tuple:
    """Per-variable byte offsets (layout or sequential fallback) + sizes."""
    offsets = {}
    elem_sizes = {}
    running = 0
    for vname, vtype, vdims in vars_list:
        elem_size = type_size(vtype, flags)
        elem_sizes[vname] = elem_size
        offsets[vname] = member_offsets.get(vname, running)
        if vdims:
            arr_size = 1
            for d in vdims:
                if isinstance(d, list):
                    lo, hi = dim_bounds(d)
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


def bd_emit_data_init(var_name, init_val, vars_list, offsets,
                      elem_sizes, member_dims, cb_sym, flags,
                      target_types: Dict[str, str] = None) -> list:
    """Emit the write statements for one DATA variable's values."""
    base_name, indices = parse_var_name(var_name)
    var_offset = offsets.get(base_name, 0)
    cpp_type_str = F2C_INTEGER_CTOR
    var_dims = None
    elem_size = flags.int_width
    for vn, vt, vd in vars_list:
        if vn == base_name:
            cpp_type_str = cpp_type(vt)
            elem_size = elem_sizes.get(vn, type_size(vt, flags))
            var_dims = vd
            break
    # Dimensions are authoritative in the COMMON layout (the BLOCK DATA
    # unit's COMMON declaration may omit them, e.g. DIMENSION/type
    # declarations elsewhere in the unit).
    if base_name in member_dims:
        var_dims = member_dims[base_name]
    # The DATA object's own Fortran type is the semantic authority for the
    # stored bit pattern: when the target is an EQUIVALENCE alias of a
    # COMMON member, the value is stored as the DATA object's type —
    # EQUIVALENCE is storage overlap without type conversion (F77 8.4).
    # e.g. DATA NPENS(1,1)/64/ writes INTEGER 64 even when NPENS aliases a
    # REAL COMMON member.
    ft = (target_types or {}).get(var_name)
    if ft:
        cpp_type_str = cpp_type(ft)
        elem_size = type_size(ft, flags)
    # Values: a single literal, or a list for array-valued initializers
    # (DATA A /1,2,3/ — one element per value).
    values = init_val if isinstance(init_val, list) else [init_val]
    # CHARACTER*N members take string-literal DATA values; decided from
    # the Fortran type string (the semantic authority), never from a
    # rendered C++ type name.
    is_char = is_char_ftype(ft) if ft else is_char_ftype(vt)
    stmts = []
    for i, val in enumerate(values):
        if indices:
            # Explicitly subscripted target (e.g. A(2)): values fill the
            # successive array elements.  F77 DATA semantics: the remaining
            # values are stored contiguously from the subscripted element in
            # storage order, one element per value — the i-th successor sits
            # i*elem_size bytes past the start (column-major storage is
            # contiguous, so a flat index i maps to byte offset i*elem_size).
            # Expanding through the anchor member's own dimensions instead
            # (flat_element_offset) would wrap around modulo the member's
            # extent when the DATA object is an EQUIVALENCE alias larger than
            # the anchored member (e.g. DATA RFMTS(8) aliasing STA(2) in
            # /GAPEQ/): values beyond STA would overwrite STA(1..2) instead of
            # flowing into the following COMMON members.
            elem_off = element_offset(
                indices, var_dims, elem_size) + i * elem_size
        else:
            # Bare array name: expand element i in column-major order.
            elem_off = flat_element_offset(i, var_dims, elem_size)
        total_offset = var_offset + elem_off
        stmts.append(CppExprStmt(expr_obj=CppBinaryOp(
            left=CppUnaryOp(op="*", operand=CppReinterpretCast(
                target_type=f"{cpp_type_str}*",
                inner=CppBinaryOp(
                    left=CppVariableRef(name=cb_sym),
                    op=" + ",
                    right=CppLiteral(value=str(total_offset))))),
            op=" = ",
            right=init_value_expr(val, cpp_type_str, is_char))))
    return stmts


def type_size(ftype: str, flags: TypeMappingFlags = None) -> int:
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


def cpp_type(ftype: str) -> str:
    upper = ftype.upper()
    if upper == "INTEGER": return F2C_INTEGER_CTOR
    if upper == "REAL": return F2C_REAL_CTOR
    if upper in ("DOUBLE PRECISION", "DOUBLE"): return F2C_DOUBLE_CTOR
    if upper == "COMPLEX": return complex_ctor_name(False)
    if upper == "LOGICAL": return F2C_LOGICAL_CTOR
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
            return complex_ctor_name(sz != 8)
        return F2C_LOGICAL_CTOR
    return F2C_INTEGER_CTOR


def is_char_ftype(ftype: str) -> bool:
    """True when a Fortran type is CHARACTER with an explicit length."""
    return bool(re.match(r'CHARACTER\*\d+', (ftype or '').upper()))


def fortran_char_to_cpp(val: str) -> str:
    s = str(val)
    if (s.startswith("'") and s.endswith("'")) or (s.startswith('"') and s.endswith('"')):
        quote = s[0]
        s = s[1:-1]
        s = s.replace(quote * 2, quote)
    s = s.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{s}"'
