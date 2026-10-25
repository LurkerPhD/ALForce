"""
BLOCK DATA → CppIR constructor-statement construction
(extracted from ``BlockDataGenPass`` — audit B2).

Builds the CppIR statements that initialize one COMMON block from its
BLOCK DATA entries.  Pure functions: everything comes in via arguments.
The pass keeps grouping / naming / orchestration.
"""

from __future__ import annotations
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from src.cpp_ir.nodes import (
    CppVarDecl, CppExprStmt, CppIf, CppFunction, CppStatement,
)
from src.cpp_ir.expressions import (
    CppExpression, CppStringLiteral, CppFunctionCall,
    CppUnaryOp, CppBinaryOp, CppVariableRef, CppLiteral,
    CppReinterpretCast,
)
from src.cpp_ir.cpp_types import CppFundamentalType
from src.cpp_ir.emitter import emit_abi_func_name
from src.abi.names import F2C_INTEGER_CTOR, complex_ctor_name, F2C_INTEGER_NAME
from src.pipeline_utils import PipelineError
from src.param_expr import resolve_hir_param_expr
from src.type_mapping import (
    TypeMappingFlags, hollerith_chars, hollerith_type_name,
    fortran_scalar_cpp_name, fortran_scalar_size,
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


def dim_bounds(d: Sequence[float]) -> Tuple[Union[int, float], Union[int, float]]:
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


def element_offset(indices: Sequence[int],
                   dims: Optional[Sequence[Sequence[float]]],
                   elem_size: int) -> int:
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


def flat_element_offset(flat_idx: int, dims: Optional[Sequence[Sequence[float]]],
                        elem_size: int) -> int:
    """Byte offset of element ``flat_idx`` (0-based) in column-major order."""
    offset = 0
    stride = 1
    _dims = dims or []
    for k in range(len(_dims)):
        lo, hi = dim_bounds(_dims[k])
        extent = int(hi) - int(lo) + 1
        if extent < 1:
            extent = 1
        idx = int(lo) + (flat_idx % extent)
        flat_idx //= extent
        offset += (idx - int(lo)) * stride
        stride *= extent
    return offset * elem_size


def _complex_part_text(part: Any, param_values: Optional[Dict[str, str]] = None
                       ) -> Optional[str]:
    """C++ literal text for one COMPLEX real/imag DATA part.

    A DATA complex literal reaches blockdata as a two-element list.  Numeric
    parts are typed scalar literals (the representation the expression and
    local-variable DATA paths share); the HIR also carries the historical
    numeric-name shape (``HirVariable(name='1.0')``) for parts that arrive as
    raw numeric text.  Both yield their numeric text.  A part that names a
    constant (``DATA C /(K,2.0)/`` with ``K`` a PARAMETER) folds to that
    constant's value through the shared constant-expression renderer
    (*param_values* is this file's PARAMETER table).  A part that resolves to
    neither yields None, so init_value_expr raises a loud conversion error
    rather than emitting the unrendered node into the generated C++ (audit
    round-16 F-2).
    """
    lit_type = getattr(part, 'lit_type', None)
    if lit_type and str(lit_type).upper() in ("INTEGER", "REAL", "DOUBLE"):
        return str(getattr(part, 'value', part))
    name = getattr(part, 'name', None)
    if name and _is_numeric_text(name):
        return name
    if isinstance(part, str) and _is_numeric_text(part):
        return part
    return resolve_hir_param_expr(part, param_values)


def _is_numeric_text(s: str) -> bool:
    """True when *s* is a plain Fortran/C++ numeric token (``1.0``, ``-2.5e0``).

    Used to tell a numeric real/imag part carried as a name (the HIR models
    raw DATA numeric text as a variable whose name is the text) from a real
    identifier (PARAMETER) reference.  The D→E exponent normalization has
    already run at parse time, so the text is C++-valid.
    """
    t = s.strip()
    if not t:
        return False
    if t[0] in "+-":
        t = t[1:]
    if not t:
        return False
    # INTEGER text (no radix / exponent marker)
    if t.isdigit():
        return True
    # REAL/DOUBLE text: digits with '.', 'e'/'E', or both; reject '_'-kind
    # suffixes and identifiers ('1.0_8', 'rp').
    if "_" in t or not any(c.isdigit() for c in t):
        return False
    return all(c.isdigit() or c in ".eE+-" for c in t)


def init_value_expr(val: Any, cpp_type_str: str, is_char: bool,
                    param_values: Optional[Dict[str, str]] = None) -> CppExpression:
    """Build the RHS CppExpression for one DATA initializer value.

    Hollerith literals (``4HEQSS``) are packed with the runtime helper
    ``f2c::hollerith<T>`` — the same mapping the expression lowering uses.
    A value that names a constant (``DATA I /K/`` with ``K`` a PARAMETER) —
    the standard Fortran idiom — or a constant expression over named
    constants is folded to its constant VALUE through
    ``resolve_hir_param_expr`` (the shared HIR constant-expression renderer
    that ParamCollectPass / ModuleUsePass also use), with *param_values*
    carrying this file's PARAMETER table (name → rendered constant).
    COMPLEX / DOUBLE COMPLEX values emit the runtime complex constructor
    (``f2c_c8(re, im)`` / ``f2c_c16(re, im)``) keyed to the parsed
    member type — the HIR value is a two-element real/imag list, so a bare
    ``CppLiteral(value=str(raw))`` would render the Python repr into the
    generated C++ (audit F-1).

    Folding rather than referencing the file-scope constant is required by
    the BLOCK DATA constructor's execution order: it is emitted as a
    file-scope ``__attribute__((constructor))``, which runs BEFORE this
    translation unit's dynamic initialization, so a reference to a
    constant whose own definition needs dynamic initialization (``static
    f2c_c8 z = f2c_c8{1.0, 2.0};`` — a non-constexpr constructor)
    would read it as zero.  The folded value is the same text the constant
    is defined with, so the two can never disagree.

    The tail is STRUCTURED (audit round-17 F-1): only a representation this
    function knows how to render (scalar literal / hollerith / folded
    constant expression / two-part complex list) may reach the generated
    C++.  Anything else raises — stringifying an unrendered node produces
    C++ that cannot compile while the conversion still reports success.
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
    if lit_type is None:
        # ── Named constant / constant expression value ──
        # A plain Python scalar is an already-rendered literal (the value is
        # the C++ text).  bool is checked first: it is an int subclass, and
        # its C++ spelling is not the Python one.
        if isinstance(val, bool):
            return CppLiteral(value="true" if val else "false")
        if isinstance(val, (int, float)):
            return CppLiteral(value=str(val))
        ref_name = getattr(val, 'name', None)
        if isinstance(ref_name, str) and _is_numeric_text(ref_name):
            # Historical HIR shape: raw DATA numeric text modelled as a
            # variable whose name is the text (see _complex_part_text).
            return CppLiteral(value=ref_name.strip())
        folded = resolve_hir_param_expr(val, param_values)
        if folded is not None:
            return CppLiteral(value=folded)
        raise PipelineError(
            "BLOCK DATA DATA value is not a renderable compile-time constant "
            f"({val!r}) — cannot emit a C++ initializer for it")
    if is_char:
        return CppStringLiteral(value=fortran_char_to_cpp(raw))
    if lit_type and str(lit_type).upper() in ("COMPLEX", "DOUBLE_COMPLEX") \
            and isinstance(raw, list) and len(raw) >= 2:
        re_text = _complex_part_text(raw[0], param_values)
        im_text = _complex_part_text(raw[1], param_values)
        if re_text is not None and im_text is not None:
            # Constructor keyed to the member's parsed C++ type (the semantic
            # authority), never to a rendered literal form.  The double check
            # compares against the ABI-name authority (complex_ctor_name),
            # never a hand-written "f2c_..." literal (铁律 2 extension).
            # ``f2c_c16`` is the 16-byte object — an 8-byte COMPONENT — and
            # every other complex name carries its own component width.
            is_double = (cpp_type_str == complex_ctor_name(8))
            return CppFunctionCall(
                name=complex_ctor_name(8 if is_double else 4),
                args=[CppLiteral(value=re_text),
                      CppLiteral(value=im_text)])
        # A COMPLEX DATA value whose real/imag part is not renderable as a C++
        # literal (neither numeric text nor a constant this file defines, e.g.
        # a variable reference — DATA requires a constant) must FAIL LOUDLY:
        # the previous fallthrough emitted the Python repr of the node list
        # into the generated C++, which cannot compile (audit round-16 F-2).
        # A loud conversion error is the same contract round-14 F2 applied to
        # unknown type strings.
        raise PipelineError(
            "BLOCK DATA complex DATA value has an unresolvable real/imag part "
            f"({raw!r}) — cannot emit a C++ complex constructor for member "
            f"type '{cpp_type_str}'")
    # ── Scalar literal: the only remaining renderable representation ──
    if lit_type is not None:
        kind = str(lit_type).upper()
        if kind in ("INTEGER", "REAL", "DOUBLE"):
            return CppLiteral(value=str(raw))
        if kind == "LOGICAL":
            # The parser models a LOGICAL literal's value as a Python bool,
            # so stringifying it would emit `= True` (not C++).  Same mapping
            # the expression-literal lowering applies.
            if isinstance(raw, (bool, int, float)):
                return CppLiteral(value="true" if raw else "false")
            return CppLiteral(
                value="true" if str(raw).upper() in (".TRUE.", "TRUE", "T", ".T.")
                else "false")
    raise PipelineError(
        "BLOCK DATA DATA value is not a representation this path can render "
        f"({val!r}) — refusing to stringify it into the generated C++")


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
                               flags: TypeMappingFlags,
                               param_values: Optional[Dict[str, str]] = None) -> list:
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
            member_dims, cb_sym, flags, target_types, param_values))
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


def bd_layout_view(layout: Dict[str, Any]
                   ) -> Tuple[Dict[str, int], Dict[str, List]]:
    """Member offsets/dims from the authoritative COMMON layout."""
    member_offsets = {}
    member_dims = {}
    for m in layout.get("members", []):
        member_offsets[m["name"].lower()] = m.get("offset", 0)
        member_dims[m["name"].lower()] = m.get("dimensions") or []
    return member_offsets, member_dims


def bd_var_offsets(vars_list: List[Tuple[str, str, List]],
                   member_offsets: Dict[str, int],
                   flags: TypeMappingFlags) -> Tuple[Dict[str, int], Dict[str, int]]:
    """Per-variable byte offsets (layout or sequential fallback) + sizes."""
    offsets = {}
    elem_sizes = {}
    running = 0
    for vname, vtype, vdims in vars_list:
        # type_mapping.fortran_scalar_size is the single authority for the
        # Fortran-string→byte-size mapping (deleted the hand-maintained
        # local duplicate type_size — audit round 13 F2 — that drifted on
        # DOUBLE COMPLEX, sizing a 16-byte member as the default integer).
        elem_size = fortran_scalar_size(vtype, flags)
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


def bd_emit_data_init(var_name: str, init_val: Any,
                      vars_list: List[Tuple[str, str, List]],
                      offsets: Dict[str, int], elem_sizes: Dict[str, int],
                      member_dims: Dict[str, List], cb_sym: str,
                      flags: TypeMappingFlags,
                      target_types: Optional[Dict[str, str]] = None,
                      param_values: Optional[Dict[str, str]] = None) -> List[CppStatement]:
    """Emit the write statements for one DATA variable's values."""
    base_name, indices = parse_var_name(var_name)
    var_offset = offsets.get(base_name, 0)
    cpp_type_str = F2C_INTEGER_NAME
    var_dims = None
    elem_size = flags.int_width
    for vn, vt, vd in vars_list:
        if vn == base_name:
            cpp_type_str = fortran_scalar_cpp_name(vt, flags)
            elem_size = elem_sizes.get(vn, fortran_scalar_size(vt, flags))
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
        cpp_type_str = fortran_scalar_cpp_name(ft, flags)
        elem_size = fortran_scalar_size(ft, flags)
    # Values: a single literal, or a list for array-valued initializers
    # (DATA A /1,2,3/ — one element per value).
    values = init_val if isinstance(init_val, list) else [init_val]
    # CHARACTER*N members take string-literal DATA values; decided from
    # the Fortran type string (the semantic authority), never from a
    # rendered C++ type name.
    is_char = is_char_ftype(ft) if ft else is_char_ftype(vt)
    stmts: List[CppStatement] = []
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
            right=init_value_expr(val, cpp_type_str, is_char, param_values))))
    return stmts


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
