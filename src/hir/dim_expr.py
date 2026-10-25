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
from typing import Any, Callable, List, Mapping, Optional, Set, Tuple

from src.hir.nodes import HirArrayRef, HirDim, HirExpr, HirLiteral
from src.symbol_table import ScopedSymbolTable
# The constant-extent fold is pure arithmetic over an expression STRING — no
# Fortran or HIR knowledge — so it lives one layer down where ``cpp_ir`` can
# reach it without importing ``hir``.
from src.const_extent import fold_const_extent, nonneg_extent


def cpp_name_of(gs: Optional[ScopedSymbolTable], name: str) -> str:
    """Resolve a Fortran variable name to its C++ ``cpp_name``.

    ``gs`` is the scoped symbol table (``ctx.global_symbols``); the lookup
    follows the caller's current-unit scope.  Unknown names return the raw
    name unchanged — the same fallback the symbolic-string bound path uses.
    """
    sym = gs.get(name) if gs is not None else None
    return sym.cpp_name if (sym and sym.cpp_name) else name


def constant_extent(d: HirDim) -> Optional[int]:
    """One dimension's extent, when both bounds are compile-time constants.

    F2018 5.3.8.3: the subscript range of a dimension is the values between
    and including its bounds "provided the upper bound is not less than the
    lower bound.  If the upper bound is less than the lower bound, the range
    is empty, the extent in that dimension is zero, and the array is of zero
    size."  The extent is therefore ``max(ub - lb + 1, 0)`` — never negative.
    ``INTEGER, PARAMETER :: a(-1)`` is a ZERO-SIZED constant array (its
    dimension is ``1:-1``), and spelling the raw difference emitted
    ``static f2c_i4 a[-1] = 1;``, which is not a declaration at all: the C++
    compiler rejected the whole file and every name after it
    (gap_dg_shape_11).

    ``None`` when the extent is a RUNTIME fact (a symbolic or expression
    bound), where no clamp can be applied at translation time.  This is the
    ONE place the rule is applied; the array-layout mapper and the named
    constant's SHAPE fold both read it rather than restating
    ``ub - lb + 1``.
    """
    if not isinstance(d.upper, int):
        return None
    if d.lower_expr is not None:
        return None
    lo = d.lower if isinstance(d.lower, int) else 1
    return max(d.upper - lo + 1, 0)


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
                     is_raw_array: Optional[Callable[[str], bool]] = None,
                     resolve_call: Optional[Callable[[Any], Optional[str]]] = None,
                     symbol_lookup: Optional[Callable[[str], Any]] = None,
                     extends_map: Optional[Mapping[str, str]] = None,
                     struct_members: Optional[Mapping[str, Any]] = None
                     ) -> Optional[str]:
    """Convert a parsed dimension-bound ``HirExpr`` to a C++ expression string.

    ``resolve_name(name)`` maps a Fortran variable name to its C++ identifier
    (``global_symbols`` ``cpp_name`` lookup at the call site); it may return
    ``None`` or the raw name for unknown symbols.  ``is_raw_array(name)``
    answers whether that name is backed by a raw C array (the caller's
    ``raw_names`` set); it is consulted ONLY for array-element bounds,
    and defaults to "no" so callers without a symbol table keep the previous
    behaviour.  ``resolve_call(call)`` is consulted FIRST for a call node and
    answers it as a whole; it exists for an inquiry over a variable whose
    VALUE is a fact about a declaration rather than about the name — the
    result variable's own ``LEN``, whose length is the function's result
    character length specifier (``dimension r(len(r)+1)``).  ``None`` falls
    through to the ordinary intrinsic rendering.  Returns ``None`` when the
    expression is outside the supported constant/symbolic subset.

    ``symbol_lookup(name)`` answers that name's SYMBOL-TABLE entry.  It is
    the authority for the one question a bound cannot answer from the
    expression node alone — whether the base object is POLYMORPHIC, whose
    components live behind the descriptor's ``data`` (``_member_to_str``).
    A symbol entry is needed rather than a type: ``CLASS(t)`` and ``TYPE(t)``
    share one declared type NAME (the parser normalizes the spelling), so
    polymorphism lives in the symbol's own flag, never in its type.
    """
    from src.hir.nodes import (
        HirLiteral, HirVariable, HirBinaryOp, HirUnaryOp, HirFunctionCall,
        HirArrayRef, HirCallArg, HirMemberAccess,
    )
    from src.intrinsics import runtime_name, type_directed_runtime_name

    # EVERY recursive descent goes through this forwarder.  The parameters
    # below are not all used at every level, but they are AUTHORITY: a bound
    # like ``size(self%foo_s)`` reaches the member renderer only by
    # recursing into the CALL's arguments, and a recursion that passed just
    # ``(resolve_name, is_raw_array, resolve_call)`` starved it of
    # ``symbol_lookup`` — so ``_member_to_str`` saw no symbol, answered "not
    # polymorphic", and emitted ``size(self.foo_s)`` against a
    # ``class_desc`` (measured: gap_dg_pr92586's result-variable extent).
    def _recur(sub: Optional[HirExpr]) -> Optional[str]:
        return dim_bound_to_str(sub, resolve_name, is_raw_array,
                                resolve_call, symbol_lookup, extends_map,
                                struct_members)

    if expr is None:
        return None
    if isinstance(expr, HirLiteral):
        return _lit_to_str(expr)
    if isinstance(expr, HirVariable):
        name = (expr.name or "").lower()
        return resolve_name(name) or name
    if isinstance(expr, HirUnaryOp):
        operand_str = _recur(expr.operand)
        if operand_str is None:
            return None
        # A unary parent is the tightest binding there is, so its operand is
        # always guarded: ``-(A+B)`` is not ``-a + b``.
        guarded = _operand_str(expr.operand, operand_str)
        return f"-{guarded}" if expr.op == "-" else f"+{guarded}"
    if isinstance(expr, HirBinaryOp):
        left = _recur(expr.left)
        right = _recur(expr.right)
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
        return _array_element_to_str(expr, resolve_name, is_raw_array,
                                     resolve_call)
    if isinstance(expr, HirMemberAccess):
        return _member_to_str(expr, resolve_name, is_raw_array, resolve_call,
                              symbol_lookup, extends_map, struct_members)
    if isinstance(expr, HirFunctionCall):
        if resolve_call is not None:
            # A call the caller can answer as a whole (the result variable's
            # own LEN — see the docstring) outranks the intrinsic table.
            answered = resolve_call(expr)
            if answered is not None:
                return answered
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
            s = _recur(inner)
            if s is None:
                return None
            args.append(s)
        return f"{c_name}({', '.join(args)})"
    return None


def _declared_member_type(target: Any, symbol_lookup: Optional[Callable[[str], Any]],
                          struct_members: Optional[Mapping[str, Any]]) -> Any:
    """The DECLARED C++ type of a member access's BASE object.

    The one question a bound such as ``a%b%c`` needs answered about ``a%b``:
    is it a descriptor (``f2c::scalar_ptr``/``f2c::class_desc``), in which
    case ``c`` is reached with ``->``, or a plain object (``.``)?  Two
    authorities can answer it, and which one applies is fixed by the base's
    shape, not by preference:

    * a NAME — the symbol table's declared type;
    * a MEMBER ACCESS — the struct-member table, keyed by the declaring
      struct and the component name.  This is the same table
      ``ExprTypeResolutionPass`` builds its own member answers from, so a
      bound and an expression cannot disagree about a component's type.

    ``None`` when neither applies (a call, an element), which leaves the
    caller's original operator untouched.
    """
    from src.hir.nodes import HirMemberAccess as _HMA, HirVariable as _HV
    if isinstance(target, _HMA) and getattr(target, 'member', None) \
            and struct_members:
        # The struct that DECLARES this component is the base's own declared
        # type — followed one link further back for a nested chain.  The
        # answer is that component's declared CppType, so the caller can ask
        # whether the LINK ITSELF is a descriptor.
        _oname = _type_name_of(_declared_member_type(
            target.target, symbol_lookup, struct_members))
        if _oname:
            return (struct_members.get(_oname.lower()) or {}).get(
                target.member.lower())
        return None
    if isinstance(target, _HV) and getattr(target, 'name', None) \
            and symbol_lookup is not None:
        _sym = symbol_lookup(target.name.lower())
        if _sym is not None:
            return getattr(_sym, 'cpp_type', None)
    return None


def _type_name_of(t: Any) -> Optional[str]:
    """The struct NAME a declared type states, or None.

    ``CppNamedType`` is a derived-type object and ``CppTemplateType`` is a
    wrapper AROUND one (``scalar_ptr<T>``, ``class_desc<T>``): the member
    table is keyed by the inner name for both, because the components of a
    descriptor's pointee are the pointee type's.
    """
    from src.cpp_ir.cpp_types import CppNamedType as _CNT, \
        CppTemplateType as _CTT
    if isinstance(t, _CNT):
        return t.name
    if isinstance(t, _CTT) and isinstance(t.element_type, _CNT):
        return t.element_type.name
    return None


def _member_to_str(expr: Any,
                   resolve_name: Callable[[str], Optional[str]],
                   is_raw_array: Optional[Callable[[str], bool]],
                   resolve_call: Optional[Callable[[Any], Optional[str]]] = None,
                   symbol_lookup: Optional[Callable[[str], Any]] = None,
                   extends_map: Optional[Mapping[str, str]] = None,
                   struct_members: Optional[Mapping[str, Any]] = None
                   ) -> Optional[str]:
    """Render a derived-type COMPONENT used as an array bound.

    A component of a scalar object is a legal specification expression
    (F2018 8.5.8.2) — ``INTEGER :: y(x%i1)`` takes its extent from a
    component of another dummy.  Without this case the bound rendered as
    ``None`` and the caller's ``or "0"`` fallback silently produced a
    ZERO-LENGTH dummy: measured on gap_dg_nested_modules_3, where ``y`` was
    bound as a view of extent 0 and ``y = 1`` wrote nothing (STOP 1).

    The component is a struct FIELD, so the spelling is the same
    ``target.member`` the expression lowering emits: the target through the
    caller's name resolver, the member through the identifier escape the
    struct DEFINITION uses (``AbiTarget.safe_ident``), so the declaration and
    the use cannot disagree.

    Declined (``None``) when the bound is not a scalar component: a PART
    REFERENCE (``a%c`` over an array of derived type) denotes an ARRAY whose
    value is not an integer bound, and an array-valued member
    (``x%v(i)``) is a call/element this subset does not reduce either.
    """
    if expr.part_ref_of_array or expr.indices \
            or getattr(expr, 'inherited_chain', None):
        return None
    # The target recurses with the FULL parameter set for the same reason
    # ``dim_bound_to_str``'s own forwarder exists: a nested member chain
    # (``a%b%c``) reaches another ``_member_to_str``, which needs the same
    # symbol authority to answer whether ITS base is polymorphic.
    target = dim_bound_to_str(expr.target, resolve_name, is_raw_array,
                              resolve_call, symbol_lookup, extends_map,
                              struct_members)
    if target is None:
        return None
    from src.abi.target import DEFAULT_TARGET
    member = DEFAULT_TARGET.safe_ident(expr.member)
    # ── A component of a POLYMORPHIC entity ──
    # ``class(t) :: a`` is ``f2c::class_desc<t>``: the entity's ADDRESS plus
    # the token naming its dynamic type.  The components ``a%c`` denotes are
    # the DECLARED type's (F2018 7.5.1), and the declared type's object is
    # what the descriptor DESIGNATES — the descriptor itself has no ``c``
    # field and cannot have one, since the dynamic type may be any extension.
    # The reach is therefore the descriptor's ``data``, the same spelling the
    # EXPRESSION lowering uses (``expr_hir._lower_member_access``); without it
    # this renderer emitted ``a.max_degree`` against a ``class_desc`` and the
    # declaration did not compile (measured: gap_dg_unresolved_fixup_1,
    # ``integer :: get_neighbors(A%max_degree)`` with ``class(bsr_matrix) A``).
    #
    # The question is asked of the target's TYPE — the authority — through the
    # ONE predicate both halves share, never of the rendered text: a spelling
    # test would also match a genuine ``class_desc`` component.
    from src.hir.owning import member_base_is_polymorphic as _poly_base_q
    _tgt_type = getattr(expr.target, 'cpp_type', None)
    _sym = None
    # The base's own Fortran name, read unconditionally: the substitution test
    # below compares it against the RENDERED spelling, and a renderer that got
    # no symbol table (a layout rendered for a scope with nothing to say) must
    # still be able to make that comparison.
    _tn = (getattr(expr.target, 'name', '') or '').lower()
    if symbol_lookup is not None:
        if _tn:
            _sym = symbol_lookup(_tn)
            if _tgt_type is None:
                _tgt_type = getattr(_sym, 'cpp_type', None)
    _via_ptr = bool(expr.via_pointer)
    # A name this scope does not hold means the reference is being rendered
    # for a DIFFERENT scope: an array-valued result's extent is written
    # against the callee's dummies and rendered here with each of them
    # replaced by the actual bound to it.  ``expr.via_pointer`` records the
    # reach for the CALLEE's object (a ``class(t)`` dummy is a descriptor, so
    # ``->``), and carrying it onto the substitute applied a descriptor reach
    # to a concrete object (measured: gap_dg_pr92586's ``data->n_foo_s`` for
    # a ``type(data_t)`` actual).  Only this scope's symbol table may then
    # state the reach.
    # A POLYMORPHIC base is asked of the SYMBOL (its own flag), because
    # ``CLASS(t)`` and ``TYPE(t)`` carry the same declared type NAME — the
    # descriptor the entity becomes is the fact, and only the symbol records
    # it.  The type test stays for a base reached through an already-typed
    # expression (a SELECT TYPE view, an element of a polymorphic array).
    # Both facts are read by ONE function so the expression renderer cannot
    # answer this question differently (it did — see
    # ``member_base_is_polymorphic``).
    # A SUBSTITUTED base is the CALLER's object: the extent was written
    # against the callee's dummies and is rendered here with each of them
    # replaced by the actual bound to it.  The question is asked of the
    # RESOLVER, which is the one structure that knows whether it answered for
    # this name.
    #
    # What the text is compared AGAINST is this scope's own spelling of the
    # name — the symbol's ``cpp_name`` — never the bare Fortran name.  A name
    # whose C++ identifier is mangled or escaped (``this`` → ``this_``) made
    # every SAME-scope reference look like a substitution: the descriptor
    # reach this scope's own symbol records was then dropped, and the bound
    # named a component of the ``class_desc`` wrapper itself instead of the
    # object it designates (measured: gap_dg_allocate_with_source_6's
    # ``dimension(this%n-1)``, which rendered ``this_.n`` in the same unit
    # whose next statement correctly rendered ``this_.data->n``).
    #
    # The cross-scope hazard this comparison exists for is unaffected: a
    # callee dummy bound to a DIFFERENT caller object renders that object's
    # spelling, which is not this scope's spelling of the dummy's name — and
    # when this scope holds no such name at all, the Fortran name is the only
    # spelling there is, which is the previous behaviour.
    _own_spelling = _tn
    if _sym is not None:
        _own_spelling = getattr(_sym, 'cpp_name', None) or _tn
    _substituted = bool(_tn) and resolve_name(_tn) is not None \
        and target != _own_spelling
    _poly_base = _poly_base_q(expr.target, symbol_lookup,
                              rendered_as=(target if _substituted else None))
    # The recorded reach belongs to the scope the node was TYPED in.  When the
    # base is being rendered as something OTHER than its own name, the
    # reference is a SUBSTITUTION (the callee's dummy standing for the
    # caller's actual, or an element of it), and the caller's expression
    # ALREADY states its own reach — ``data->n`` needs no second ``->``,
    # ``self.data->foo(i)`` is an lvalue, not a descriptor.  So the callee's
    # recorded operator does not carry over (measured: gap_dg_pr92586's
    # ``self.data->foo(ith)->foo_s``).
    #
    if _substituted:
        _via_ptr = False
    if _poly_base:
        target = f"{target}.data"
        _via_ptr = True
    # ── A base that is itself a SCALAR DESCRIPTOR ──
    # ``a%b%c`` where ``b`` is a POINTER/ALLOCATABLE component: ``a%b`` is the
    # descriptor OBJECT (``f2c::scalar_ptr<T>``), and the component ``c``
    # belongs to the object it holds — so the reach is ``a.b->c``, never
    # ``a.b.c`` (C++ looks ``c`` up in the wrapper's own type first and finds
    # nothing).  ``ExprTypeResolutionPass._note_descriptor_reach`` states this
    # for a TYPED node and the expression renderer reads its flag; a
    # declaration's bound is rendered from HIR that was never typed that way,
    # so the same answer is read here from the two authorities that carry it:
    # the struct-member table (which type declares ``b``) and the symbol table
    # (a base that is a NAME).
    if not _poly_base and not _substituted:
        from src.cpp_ir.cpp_types import is_scalar_descriptor_type as _is_sd_d
        _base_decl = _declared_member_type(expr.target, symbol_lookup,
                                           struct_members)
        if _is_sd_d(_base_decl):
            _via_ptr = True
    # ── An INHERITED component ──
    # ``TYPE, EXTENDS(parent) :: child`` CONTAINS the parent's object, so a
    # parent component named on the child is reached through that nesting
    # (F2018 7.5.1): ``child.parent.<member>``, the spelling the struct
    # DEFINITION emits (a nested member plus ``operator parent&()``).
    # Rendering ``child.<member>`` asks the child struct for a field it does
    # not have — measured on gap_dg_unresolved_fixup_2, whose
    # ``integer :: get_neighbors(A%max_degree)`` names ``matrix``'s component
    # of a ``bsr_matrix``.
    #
    # The tables are the ones the caller threads in, which are the SAME ones
    # ``ExprTypeResolutionPass`` reads to record ``inherited_chain`` on an
    # ordinary reference — so a bound and an expression spell the parent hop
    # identically instead of each deriving it.  The child's OWN table wins: a
    # child that declares a component of the same name keeps the flat
    # spelling, exactly as the expression path does.
    #
    # The two hops COMPOSE and their order is fixed by the shapes: the
    # descriptor's ``data`` is a POINTER to the object, the parent is a
    # nested FIELD of that object.  So a polymorphic child is
    # ``a.data->parent.member`` (measured: gap_dg_unresolved_fixup_1, the
    # same program with ``class(bsr_matrix)`` instead of ``type``).
    _mname = (expr.member or "").lower()
    _sn = getattr(getattr(_sym, 'cpp_type', None), 'name', None)
    if extends_map and struct_members and _sn:
        _own = (struct_members.get(_sn.lower()) or {})
        if _mname not in _own:
            _parent = (extends_map.get(_sn.lower()) or '')
            while _parent:
                if _mname in (struct_members.get(_parent.lower()) or {}):
                    # The parent is a FIELD OF THE OBJECT, so it takes the
                    # operator the object itself took: ``->`` when the base
                    # is a descriptor's ``data`` pointer, ``.`` otherwise.
                    # After this hop the target IS an lvalue object, so the
                    # component access that follows is always ``.``.
                    _pop = "->" if _via_ptr else "."
                    target = (f"{target}{_pop}"
                              f"{DEFAULT_TARGET.safe_ident(_parent)}")
                    _via_ptr = False
                    break
                _parent = (extends_map.get(_parent.lower()) or '')
    # Member access binds tighter than every operator this renderer emits,
    # so a computed target is the only one that needs grouping.
    return (f"{_operand_str(expr.target, target, None)}"
            f"{'->' if _via_ptr else '.'}{member}")


def _array_element_to_str(expr: HirArrayRef,
                          resolve_name: Callable[[str], Optional[str]],
                          is_raw_array: Optional[Callable[[str], bool]],
                          resolve_call: Optional[Callable[[Any], Optional[str]]] = None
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
    idx_strs = [dim_bound_to_str(i, resolve_name, is_raw_array, resolve_call)
                for i in expr.indices]
    if any(s is None for s in idx_strs):
        return None
    # The guard above proves every element rendered; narrow it for the type
    # checker (the comprehension cannot carry that proof in its element type).
    parts: List[str] = [s for s in idx_strs if s is not None]
    # ALWAYS the Fortran spelling: the element is ``k(i)``, never a flat
    # ``k[i - lb]``.  There is no bare C array left to subscript — every
    # array is a container with a 1-based ``operator()`` — so the raw-array
    # branch that used to compute a column-major flat offset here is gone.
    # It was also WRONG for a compile-time-shaped PARAMETER array, which is
    # emitted as ``f2c::array`` (``_build_param_globals``) yet was classified
    # "bare" by shape, so ``A(KP(1))`` rendered ``a(kp[0])`` inside one
    # declaration and ``kp(1)`` in the next (dim_bound_array_element.f).
    return f"{cpp}({', '.join(parts)})"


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


def has_assumed_rank(dimensions: List[HirDim]) -> bool:
    """True when a declaration's dimension list is the ``..`` marker (R825).

    An assumed-rank dummy's rank is a property of the ACTUAL, carried by the
    descriptor at run time; there is no compile-time extent list.  Every
    producer of a ``CppArrayType`` reads this flag from the HIR dimension
    list rather than re-deriving "is the extent list empty" from its own
    freshly built type.
    """
    return any(getattr(d, 'assumed_rank', False) for d in dimensions)


def _has_div(expr: Any) -> bool:
    """Whether an expression tree contains an integer DIVISION operator.

    ``const_extent.fold_const_extent`` excludes ``/`` from its textual fold
    for the same reason: Fortran truncates integer division toward zero and
    the constant evaluator floors, so a negative operand would fold to a
    different value.  A dimension bound is not the place to introduce that
    divergence, so such a bound is left to the regular rendering.
    """
    from src.hir.nodes import HirBinaryOp as _HBO
    if isinstance(expr, _HBO):
        if (expr.op or '').strip() == '/':
            return True
        return _has_div(expr.left) or _has_div(expr.right)
    return False


def array_layout(dimensions: List[HirDim], gs: Optional[ScopedSymbolTable],
                 name_resolver: Optional[Callable[[str], Optional[str]]] = None,
                 call_resolver: Optional[Callable[[Any], Optional[str]]] = None,
                 extends_map: Optional[Mapping[str, str]] = None,
                 struct_members: Optional[Mapping[str, Any]] = None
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

    ``name_resolver`` answers a bound's NAME in place of the scope's
    ``cpp_name``, and is consulted first: a layout rendered for a scope other
    than the one the dimension was written in — an array-valued function's
    result temp, whose extents name the CALLEE's dummy parameters but are
    built in the CALLER's scope — supplies the C++ expression each dummy is
    bound to there.  A resolver that returns ``None`` falls back to the scope,
    so callers with nothing to add pass nothing.

    ``call_resolver`` is forwarded to ``dim_bound_to_str`` for the same
    cross-scope reason: a result extent may contain an INQUIRY whose answer
    is a declaration fact of the DEFINING side (``dimension r(len(r)+1)`` —
    the function's own result character length), which the caller can state
    only by expanding that specifier.  ``None`` leaves every call to the
    ordinary intrinsic rendering.
    """
    extents = []
    lower_bounds = []
    is_assumed = False
    is_assumed_shape = False

    if has_assumed_rank(dimensions):
        # No compile-time rank exists: the descriptor the dummy binds carries
        # it.  An empty extent list is the single way this function says so
        # (``CppArrayType.is_assumed_rank`` marks the type), and every
        # reader that would size something from ``len(extents)`` must branch
        # on that flag.
        return ([], [], False, True)

    def _resolve_name(n: str) -> Optional[str]:
        if name_resolver is not None:
            bound_here = name_resolver(n)
            if bound_here is not None:
                return bound_here
        return cpp_name_of(gs, n)

    def _bound_to_str(expr: HirExpr) -> str:
        # A bound that IS a compile-time constant expression must be FOLDED,
        # not rendered: ``b(a(1))`` over a PARAMETER array, or
        # ``d(a(1)+a(2))``, is a constant because the value of a named
        # constant array element is a constant (F2018 19.3).  Rendered as
        # text, ``param_array_storage_type`` sees a "runtime" shape and
        # declares a raw C array whose extent C++ cannot fold —
        # ``static f2c_i4 b[a(1)] = 3;``, "storage size of 'b' isn't
        # constant" (gap_dg_pr91661).  The evaluation is
        # ``hir.const_expr.eval_kind_constant``'s — the one authority both
        # constant channels use — so a bound it cannot state keeps the
        # previous rendering.  Division is excluded the same way
        # ``const_extent.fold_const_extent`` excludes it: Fortran truncates
        # integer division toward zero where the evaluator floors, and a
        # bound is the wrong place to invent that divergence.
        if gs is not None and not _has_div(expr):
            from src.hir.const_expr import eval_kind_constant as _ekc
            _v = _ekc(expr, gs)
            if isinstance(_v, int) and not isinstance(_v, bool):
                return str(_v)
        return dim_bound_to_str(expr, _resolve_name,
                                lambda n: is_param_array(gs, n),
                                call_resolver,
                                # The SYMBOL TABLE's declared type: the only
                                # authority for "is this base object a
                                # POLYMORPHIC descriptor", whose components
                                # live behind its ``data`` (``_member_to_str``).
                                # ``gs`` is already here, so the fact is read
                                # from the same table that answers the name.
                                (lambda n: gs.get(n) if gs else None),
                                extends_map, struct_members) or "0"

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
            _const = constant_extent(d)
            if _const is not None:
                extents.append(str(_const))
            elif lb_str != "1" and d.lower is None:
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
                dim_name = _resolve_name(d.dim_expr) or d.dim_expr
                extents.append(f"({dim_name})-({lb_str})+1")
            else:
                extents.append(_resolve_name(d.dim_expr) or d.dim_expr)
        else:
            extents.append("0")
        lower_bounds.append(lb_str)
    return ([nonneg_extent(e) for e in extents], lower_bounds,
            is_assumed, is_assumed_shape)
