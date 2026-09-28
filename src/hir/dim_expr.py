"""Dimension-bound expression → C++ string (single shared implementation).

A dimension bound is a full Fortran expression (F2018 8.5.8.2) but, unlike
statement expressions, it never passes through ``ExprTypeResolutionPass`` or
the full lowering pipeline: bounds are constant/symbolic expressions over
integer literals, variables (resolved to their C++ ``cpp_name``) and
intrinsic calls (``MAX``/``MIN``/``SIZE``/...).  This module renders exactly
that subset — the same ``FORTRAN_INTRINSIC_TO_C`` table statement expressions
use, so a bound renders like the same expression in a DO-loop bound.

Every ``HirDim``→``CppArrayType`` converter (DeclResolutionPass,
ParamTypeResolutionPass, declaration/slice lowerers) imports this single
implementation instead of re-deriving the mapping — one authority, no
per-consumer string re-writing.
"""

from __future__ import annotations
import ast
import re
from typing import Any, Callable, List, Optional, Set, Tuple

from src.hir.nodes import HirArrayRef, HirDim, HirExpr, HirLiteral
from src.symbol_table import ScopedSymbolTable


def cpp_name_of(gs: Optional[ScopedSymbolTable], name: str) -> str:
    """Resolve a Fortran variable name to its C++ ``cpp_name``.

    ``gs`` is the scoped symbol table (``ctx.global_symbols``); the lookup
    follows the caller's current-unit scope.  Unknown names return the raw
    name unchanged — the same fallback the symbolic-string bound path uses.
    """
    sym = gs.get(name) if gs is not None else None
    return sym.cpp_name if (sym and sym.cpp_name) else name


def is_param_array(gs: Optional[ScopedSymbolTable], name: str) -> bool:
    """True when *name* is a PARAMETER array (emitted as a bare C array).

    Uses the scoped symbol table; the caller must have set the current unit
    (both extent-rendering sites do).
    """
    import os as _os
    import sys as _sys
    sym = gs.get(name.lower()) if gs is not None else None
    if _os.environ.get('F2C_TRACE_PARAM'):
        print(f"PARAM {name!r} scope={getattr(gs,'_current_unit',None)!r} "
              f"sym={sym is not None} isp={getattr(sym,'is_parameter',None)} "
              f"arr={getattr(sym,'is_array',None)}", file=_sys.stderr)
    if sym is None or not getattr(sym, 'is_parameter', False):
        return False
    from src.cpp_ir.cpp_types import CppArrayType
    return isinstance(getattr(sym, 'cpp_type', None), CppArrayType)


def raw_array_names_from_param_globals(param_globals: List[tuple]) -> Set[str]:
    """Names emitted as a bare C array because they are PARAMETER arrays.

    The accessor form differs by CONTAINER, not by name: a bare C array has
    no subscript operator, so an element is ``kp[i]``; every runtime array
    class (``f2c::arr``, ``f2c::fixed_arr``) exposes Fortran 1-based
    ``operator()``, so an element is ``arr(i)``.  Emitting ``kp(1)`` for a
    bare array is a hard compile error ("'kp' cannot be used as a function"),
    and emitting ``arr[i - lb]`` for a runtime class double-subtracts the
    bound — the two forms are not interchangeable.

    ``param_globals`` is ``ctx.param_globals``, the SAME authority
    ``_build_param_globals`` reads to decide who is emitted as a bare C array
    (``is_c_array=True`` there, built as an emit-time copy — the
    symbol-table type keeps ``is_c_array`` False, so reading that flag at a
    bound site reports every PARAMETER array as a runtime class).
    """
    from src.cpp_ir.cpp_types import CppArrayType
    return {
        p[0].lower() for p in (param_globals or [])
        if len(p) > 1 and isinstance(p[1], CppArrayType)
    }


# C++ binding strength of the operators this renderer emits, LOWEST number =
# binds TIGHTEST.  A child operand must be parenthesised whenever it would
# otherwise be re-grouped: that needs parens when the child is no tighter than
# its parent, i.e. ``child_level >= parent_level``.  ``**`` is absent on
# purpose — it renders as a ``pow(...)`` CALL, which is atomic.
_BIN_LEVEL = {"*": 1, "/": 1, "+": 2, "-": 2}
_UNARY_LEVEL = 0
# The only same-operator pairs C++'s left-to-right associativity reproduces
# exactly.  ``-`` and ``/`` are NOT associative — ``a - (b - c)`` is not
# ``a - b - c``, and for INTEGER operands neither is ``a * (b / c)`` vs
# ``a * b / c`` — so those always keep their parens.
_ASSOCIATIVE = ("+", "*")


def _operand_str(child: Optional[HirExpr], rendered: str,
                 parent_op: Optional[str] = None) -> str:
    """Wrap ``rendered`` in parens if C++ would otherwise re-group it.

    ``parent_op`` is the operator it sits under (``None`` for a unary parent,
    whose operand must still be guarded: ``-(A+B)`` is not ``-a + b``).
    """
    from src.hir.nodes import HirBinaryOp, HirUnaryOp

    if not isinstance(child, (HirBinaryOp, HirUnaryOp)):
        return rendered
    if isinstance(child, HirUnaryOp):
        child_level, child_op = _UNARY_LEVEL, child.op
    elif child.op == "**":
        return rendered  # renders as pow(a, b) — a call, already atomic
    else:
        level = _BIN_LEVEL.get(child.op)
        if level is None:
            return rendered  # unknown operator: leave the rendering alone
        child_level, child_op = level, child.op
    parent_level = (_UNARY_LEVEL if parent_op is None
                    else _BIN_LEVEL.get(parent_op))
    if parent_level is None:
        return rendered
    if child_level < parent_level:
        return rendered
    if (child_op == parent_op and parent_op in _ASSOCIATIVE):
        return rendered
    return f"({rendered})"


def dim_bound_to_str(expr: Optional[HirExpr],
                     resolve_name: Callable[[str], Optional[str]],
                     is_raw_array: Optional[Callable[[str], bool]] = None
                     ) -> Optional[str]:
    """Convert a parsed dimension-bound ``HirExpr`` to a C++ expression string.

    ``resolve_name(name)`` maps a Fortran variable name to its C++ identifier
    (``global_symbols`` ``cpp_name`` lookup at the call site); it may return
    ``None`` or the raw name for unknown symbols.  ``is_raw_array(name)``
    answers whether that name is backed by a raw C array (the caller's
    ``raw_names`` set); it is consulted ONLY for array-element bounds,
    and defaults to "no" so callers without a symbol table keep the previous
    behaviour.  Returns ``None`` when the expression is outside the supported
    constant/symbolic subset.
    """
    from src.hir.nodes import (
        HirLiteral, HirVariable, HirBinaryOp, HirUnaryOp, HirFunctionCall,
        HirArrayRef, HirCallArg,
    )
    from src.intrinsics import runtime_name, type_directed_runtime_name

    if expr is None:
        return None
    if isinstance(expr, HirLiteral):
        return _lit_to_str(expr)
    if isinstance(expr, HirVariable):
        name = (expr.name or "").lower()
        return resolve_name(name) or name
    if isinstance(expr, HirUnaryOp):
        operand_str = dim_bound_to_str(expr.operand, resolve_name, is_raw_array)
        if operand_str is None:
            return None
        # A unary parent is the tightest binding there is, so its operand is
        # always guarded: ``-(A+B)`` is not ``-a + b``.
        guarded = _operand_str(expr.operand, operand_str)
        return f"-{guarded}" if expr.op == "-" else f"+{guarded}"
    if isinstance(expr, HirBinaryOp):
        left = dim_bound_to_str(expr.left, resolve_name, is_raw_array)
        right = dim_bound_to_str(expr.right, resolve_name, is_raw_array)
        if left is None or right is None:
            return None
        if expr.op == "**":
            return f"{runtime_name('POW')}({left}, {right})"
        # No OUTER parens: this string is spliced into a larger extent formula
        # by the caller, which parenthesises the whole bound itself.  Every
        # OPERAND is parenthesised here when C++ would otherwise re-group it —
        # see ``_operand_str``.  Emitting a bare `a + b` as the right operand
        # of `*` produced `nmax * nmax + maxrhs` for the Fortran
        # `NMAX*(NMAX+MAXRHS)`, a silently undersized array.
        return (f"{_operand_str(expr.left, left, expr.op)} {expr.op} "
                f"{_operand_str(expr.right, right, expr.op)}")
    if isinstance(expr, HirArrayRef):
        return _array_element_to_str(expr, resolve_name, is_raw_array)
    if isinstance(expr, HirFunctionCall):
        c_name = runtime_name(expr.name or "")
        # A type-directed generic (MAX/MIN) needs its operand type, which a
        # dimension bound does not carry: the bound subset is integer
        # arithmetic (a Fortran dimension bound is an integer expression), so
        # the integer helper is the answer here.  Routed through the shared
        # authority rather than re-spelling the runtime name — this path used
        # to emit `max_double` for a bound while the DO loop over the SAME
        # bound emitted `max_int`, because it asked only for the flat entry
        # (round-25; the gap_char_array_decl_max_dim fixture covers it).
        c_name = type_directed_runtime_name(expr.name or "", "int") or c_name
        if c_name == (expr.name or ""):
            # Unknown name — not a table intrinsic; the bound subset has no
            # user-function mapping here.
            return None
        args = []
        for a in expr.args:
            # ``HirCallArg`` wraps the actual expression; a bare ``HirExpr``
            # may also appear (older/partial HIR), so fall back to the element
            # itself.  Narrow explicitly — a ``getattr`` default would be
            # checked against the wrong type.
            inner = a.expr if isinstance(a, HirCallArg) else a
            s = dim_bound_to_str(inner, resolve_name, is_raw_array)
            if s is None:
                return None
            args.append(s)
        return f"{c_name}({', '.join(args)})"
    return None


def _array_element_to_str(expr: HirArrayRef,
                          resolve_name: Callable[[str], Optional[str]],
                          is_raw_array: Optional[Callable[[str], bool]]
                          ) -> Optional[str]:
    """Render an array ELEMENT used as an array bound.

    An array element is a legal specification expression (F2018 8.5.8.2) —
    ``REAL(8) :: A(K(1))`` takes its extent from an element of the PARAMETER,
    dummy or module array ``K``.  Without this case the bound rendered as
    ``None`` and the caller's ``or "0"`` fallback silently produced a
    zero-length array whose every later ``A(i)`` ran off the end.

    Element access is spelled per CONTAINER, and the two are NOT
    interchangeable:

    * raw C array (``static f2c_integer kp[3]`` — how a PARAMETER array is
      emitted): its Fortran lower bound is not carried on the object, so the
      element renders ``kp[i - lb]`` against the declaration's own lb,
      exactly as the expression path renders the same element.
    * runtime array class (``f2c::arr``): ``operator()`` already subtracts the
      object's ``_lb``, so the element is ``arr(i)``.  Applying the raw-array
      form here would subtract lb twice (index (i-lb)-lb).

    Where the container cannot be determined (no symbol table) the runtime
    class form is used, matching how the overwhelming majority of arrays are
    declared.
    """
    name = (expr.name or "").lower()
    cpp = resolve_name(name) or name
    if not expr.indices or any(isinstance(i, list) for i in expr.indices):
        return None  # a section is not an element
    idx_strs = [dim_bound_to_str(i, resolve_name, is_raw_array)
                for i in expr.indices]
    if any(s is None for s in idx_strs):
        return None
    # The guard above proves every element rendered; narrow it for the type
    # checker (the comprehension cannot carry that proof in its element type).
    parts: List[str] = [s for s in idx_strs if s is not None]
    if is_raw_array is not None and is_raw_array(name):
        # Bare C array: no subscript operator, and its Fortran lower bounds
        # are not carried on the object, so the element is a flat offset —
        # column-major, against the declaration's own bounds.
        off = _flat_offset(name, parts, resolve_name)
        return f"{cpp}[{off}]" if off else None
    # Runtime array class: 1-based operator(); rank-1 is arr(i), rank>1 is
    # the variadic arr(i, j, ...).
    return f"{cpp}({', '.join(parts)})"


def _flat_offset(name: str, idx_strs: List[str],
                 resolve_name: Callable[[str], Optional[str]]) -> Optional[str]:
    """Column-major flat offset of an element of a bare C array.

    Rank 1 with the default lower bound is the overwhelmingly common case and
    needs no symbol-table access: the offset is ``idx - 1``.  A higher rank
    needs the declared shape, which this module can only obtain through a
    caller-supplied lookup; without one it returns ``None`` so the caller
    falls back rather than inventing an index.
    """
    if len(idx_strs) == 1:
        lb = _raw_array_lower_bound(name, resolve_name)
        return _offset_expr(idx_strs[0], lb)
    shape = _raw_array_shape(name, resolve_name)
    if shape is None:
        return None
    terms, stride = [], "1"
    for idx, (lb, ext) in zip(reversed(idx_strs), reversed(shape)):
        terms.append(f"({idx} - {lb}) * {stride}" if stride != "1"
                     else f"({idx} - {lb})")
        stride = ext if stride == "1" else f"{stride} * {ext}"
    return " + ".join(reversed(terms))


def _offset_expr(idx: str, lb: str) -> str:
    """``idx - lb``, folded to a literal when both are integer literals.

    The subtraction is ALWAYS applied — a bare C array is 0-based while the
    Fortran bound is not, so the default lower bound of 1 still means
    ``KP(1)`` is ``kp[0]``.  Folding keeps the common case readable
    (``kp[0]`` rather than ``kp[1 - 1]``).
    """
    try:
        return str(int(idx) - int(lb))
    except ValueError:
        return f"{idx} - {lb}"


def _raw_array_shape(name: str,
                     resolve_name: Callable[[str], Optional[str]]) -> Optional[List]:
    """Declared ``(lower bound, extent)`` per dimension of a bare C array."""
    fn = getattr(resolve_name, "shape_of", None)
    return fn(name) if fn is not None else None


def _raw_array_lower_bound(name: str,
                           resolve_name: Callable[[str], Optional[str]]) -> str:
    """The declared Fortran lower bound of a raw C array.

    ``resolve_name`` is the only symbol access this module has, so the bound
    is read through a companion lookup the callers pass in the same closure
    family; absent one, Fortran's default lower bound of 1 applies — which is
    also the only case the raw-array form needs to special-case.
    """
    fn = getattr(resolve_name, "lower_bound_of", None)
    lb = fn(name) if fn is not None else None
    return str(lb) if lb is not None else "1"


def _lit_to_str(expr: HirLiteral) -> Optional[str]:
    """Render an integer/real literal; kind suffixes are stripped (the bound
    is a count/limit, not a typed value — same narrowing the DO-loop path
    applies to plain integer bounds)."""
    lit_type = (expr.lit_type or "").upper()
    if lit_type in ("INTEGER", "REAL", "DOUBLE"):
        v = str(expr.value)
        if "_" in v:
            v = v.split("_", 1)[0]
        if lit_type != "INTEGER" and "." not in v and "e" not in v.lower():
            v += ".0"
        return v
    return None


def fold_const_extent(s: str) -> str:
    """Fold a constant integer extent expression to its value.

    An upper bound spelled as an expression reaches here as a string —
    ``B(6,6*8,4)`` renders ``"6 * 8"``, which MYSTRAN's MITC_ADD_TO_B
    declares verbatim.  That is a compile-time constant precisely when it
    names nothing, and while it stays a string every consumer is told the
    shape is a RUNTIME fact: the dummy binds as the runtime-extent
    ``f2c::arr`` instead of the folding ``farrs_view``, and each element
    access recomputes the whole index in a per-dimension loop.

    Measured: ``tests/perf/perf_elem_dummy_update.f`` 6.70x, and on the
    corpus routine itself 83 instructions against gfortran's 22 — gfortran
    hoists the index and vectorizes, g++ does neither.

    Only ``+ - *`` over integer literals and parentheses is folded.  ``/``
    and ``**`` are left alone deliberately: Fortran truncates integer
    division toward zero where Python floors it, and ``**`` can be spelled
    with the same characters as multiplication — folding either would invent
    a divergence rather than remove one.
    """
    if not isinstance(s, str):
        return s
    t = s.strip()
    if not t or '**' in t or not re.fullmatch(r'[0-9+\-*() ]+', t):
        return s
    v = _eval_int_const(t)
    return str(v) if v is not None else s


def _eval_int_const(t: str) -> Optional[int]:
    """Evaluate ``+ - *`` over integer literals, or None.

    Deliberately not ``eval``/``ast.literal_eval``: the string is already
    restricted to that character set, and walking the three operators that
    set allows is both narrower than either and immune to whatever the
    expression could otherwise mean.  ``ast.literal_eval`` would also reject
    ``6*8``, which is the case this exists for.
    """
    try:
        node = ast.parse(t, mode='eval').body
    except SyntaxError:
        return None

    def ev(n: Any) -> Optional[int]:
        if isinstance(n, ast.Constant):
            return n.value if isinstance(n.value, int) \
                and not isinstance(n.value, bool) else None
        if isinstance(n, ast.BinOp):
            a, b = ev(n.left), ev(n.right)
            if a is None or b is None:
                return None
            if isinstance(n.op, ast.Add):
                return a + b
            if isinstance(n.op, ast.Sub):
                return a - b
            if isinstance(n.op, ast.Mult):
                return a * b
            return None
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.UAdd, ast.USub)):
            v = ev(n.operand)
            if v is None:
                return None
            return v if isinstance(n.op, ast.UAdd) else -v
        return None

    return ev(node)


def array_layout(dimensions: List[HirDim], gs: Optional[ScopedSymbolTable]
                 ) -> Tuple[List[str], List[str], bool, bool]:
    """Compute a CppArrayType layout from a ``HirDim`` list.

    Returns ``(extents, lower_bounds, is_assumed, is_assumed_shape)`` — the
    single shared authority for the ``HirDim`` → ``CppArrayType`` shape
    mapping.  Every consumer (DeclResolutionPass, ParamTypeResolutionPass,
    declaration/slice lowerers) imports this instead of re-deriving it, so a
    shape the passes disagree on (expression lower bounds) cannot drift
    (audit round 4 B1: the two passes' private copies diverged on ``A(l:n)``).

    Extents are C++ expression strings; symbolic bounds resolve through
    ``cpp_name_of`` so renamed variables (intrinsic collisions) stay
    consistent between declarations and references.  Parsed expression bounds
    (``upper_expr``/``lower_expr``) render through ``dim_bound_to_str``.
    """
    extents = []
    lower_bounds = []
    is_assumed = False
    is_assumed_shape = False

    def _bound_to_str(expr: HirExpr) -> str:
        return dim_bound_to_str(expr, lambda n: cpp_name_of(gs, n),
                                lambda n: is_param_array(gs, n)) or "0"

    for d in dimensions:
        if d.lower is not None:
            lb = d.lower
            lb_str = str(lb)
        elif d.lower_expr is not None:
            lb_str = _bound_to_str(d.lower_expr)
        else:
            lb = 1
            lb_str = "1"
        if d.upper is not None:
            if lb_str != "1" and d.lower is None:
                # Expression lower bound with constant upper:
                # extent = (upper) - (lb_expr) + 1.
                extents.append(f"({d.upper})-({lb_str})+1")
            else:
                extents.append(str(d.upper - lb + 1))
        elif d.upper_expr is not None:
            upper_str = _bound_to_str(d.upper_expr)
            if lb_str != "1":
                # Extent = (upper_expr) - lb + 1 (F2018 8.5.8.3).
                extents.append(f"({upper_str})-({lb_str})+1")
            else:
                extents.append(upper_str)
        elif d.dim_expr:
            if d.dim_expr in ("*", ":"):
                extents.append("0")
                if d.dim_expr == "*":
                    is_assumed = True
                else:
                    is_assumed_shape = True
            elif lb_str != "1":
                # Symbolic upper bound with non-1 lower bound.
                # Extent = (upper_expr) - lb + 1
                dim_name = cpp_name_of(gs, d.dim_expr)
                extents.append(f"({dim_name})-({lb_str})+1")
            else:
                extents.append(cpp_name_of(gs, d.dim_expr))
        else:
            extents.append("0")
        lower_bounds.append(lb_str)
    return ([fold_const_extent(e) for e in extents], lower_bounds,
            is_assumed, is_assumed_shape)
