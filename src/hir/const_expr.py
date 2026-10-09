"""Shared constant-expression evaluator for kind/length type parameters.

KIND and CHARACTER-length type parameters (``REAL(DOUBLE)``, ``CHARACTER(N)``)
can reference named constants, including USE-imported ones.  Evaluating a
constant HIR expression to its integer value is needed by BOTH analysis
passes (``KindResolutionPass``, ``CharLenResolutionPass``) and lowering
(``_intrinsic_kind_arg``).  Passes must not be imported by lowering, so the
evaluator lives here — a single authority, imported by every consumer, never
re-implemented per layer (AGENTS Rule #8).
"""

from __future__ import annotations
from typing import Mapping, Optional

from src.hir.nodes import (
    HirLiteral, HirVariable, HirUnaryOp, HirBinaryOp, HirExpr,
    HirFunctionCall,
)
from src.symbol_table import ScopedSymbolTable


def eval_kind_constant(expr: Optional[HirExpr],
                       gs: ScopedSymbolTable,
                       seen: Optional[set] = None,
                       renames: Optional[Mapping[str, str]] = None
                       ) -> Optional[int]:
    """Evaluate a constant integer expression to a kind value.

    Resolves the named-constant forms a kind type parameter can take: a
    literal (``DOUBLE = 8``), a simple integer expression, or a reference to
    another named constant.  Returns ``None`` when the expression is not
    statically resolvable to an integer (callers then leave the declaration
    untouched rather than silently picking a wrong kind).

    *renames* is the REFERENCING unit's USE-rename alias map — the per-unit
    half of ``ctx.module_rename_map`` (``{local: original}``), the same
    authority ``expr_hir.resolve_rename`` and ``ExprTypeResolutionPass``
    dereference.  An alias is never a symbol, so a selector spelled with one
    (``use m, only: ik => json_ik`` then ``INT(x, ik)``) would otherwise be
    un-resolvable at every depth of the expression; dereferencing here — in
    the constant evaluator, the one authority every consumer imports — keeps
    the alias rule in one place instead of per-call-site.  Callers without a
    unit context omit it, which is exactly the pre-existing behaviour.
    """
    if seen is None:
        seen = set()
    if expr is None:
        return None
    if isinstance(expr, HirLiteral):
        if str(expr.lit_type).upper() in ("INTEGER", "REAL", "DOUBLE"):
            try:
                return int(expr.value)
            except (ValueError, TypeError):
                return None
        return None
    if isinstance(expr, HirUnaryOp):
        v = eval_kind_constant(expr.operand, gs, seen, renames)
        if v is None:
            return None
        return -v if expr.op == "-" else v
    if isinstance(expr, HirBinaryOp):
        left = eval_kind_constant(expr.left, gs, seen, renames)
        right = eval_kind_constant(expr.right, gs, seen, renames)
        if left is None or right is None:
            return None
        if expr.op == "+":
            return left + right
        if expr.op == "-":
            return left - right
        if expr.op == "*":
            return left * right
        if expr.op == "/":
            return left // right if right != 0 else None
        return None
    if isinstance(expr, HirFunctionCall):
        # An ISO_FORTRAN_ENV kind ARRAY (F2018 16.10.2): ``LOGICAL_KINDS(i)``
        # is its i-th kind value and ``SIZE(LOGICAL_KINDS)`` its length —
        # both fixed by the processor's kind set, which the intrinsic table
        # states.  json-fortran derives its default LOGICAL kind this way
        # (``logical_kinds(min(3,size(logical_kinds)))``); without the fold
        # the PARAMETER carried no value and every ``logical(LK)`` silently
        # took the default width.
        from src.intrinsics import intrinsic_module_kind_array
        _arr = intrinsic_module_kind_array(expr.name or "")
        if _arr is not None and expr.args:
            idx = eval_kind_constant(getattr(expr.args[0], "expr", None),
                                     gs, seen, renames)
            if idx is not None and 1 <= idx <= len(_arr):
                return _arr[idx - 1]
            return None
        if (expr.name or "").upper() in ("MIN", "MAX") and expr.args:
            # MIN/MAX of constant integers are constant expressions
            # (F2018 16.9.116 / 16.9.119 are allowed in one), and they are
            # how an index into a kind array is bounded:
            # ``logical_kinds(min(3, size(logical_kinds)))``.  Without the
            # fold the index is unknown, so the whole kind expression is —
            # and the declaration silently kept the default width.
            _vals = [eval_kind_constant(getattr(a, "expr", None), gs, seen,
                                        renames)
                     for a in expr.args]
            if any(v is None for v in _vals):
                return None
            _ints = [v for v in _vals if v is not None]
            return (min(_ints) if (expr.name or "").upper() == "MIN"
                    else max(_ints))
        if (expr.name or "").lower() == "size" and len(expr.args) == 1:
            _arg = getattr(expr.args[0], "expr", None)
            if isinstance(_arg, HirVariable):
                _a = intrinsic_module_kind_array(_arg.name or "")
                if _a is not None:
                    return len(_a)
        # ``KIND(1.d0)`` / ``KIND(1.0)`` — how LAPACK's own la_constants.f90
        # spells its kind parameters (``dp = kind(1.d0)``, ``sp = kind(1.0)``).
        # There was no branch for a call at all, so a kind selector reached
        # through one (``use LA_CONSTANTS, only: wp=>dp`` then ``real(wp)``)
        # never resolved: the declaration stayed at the flag default width.
        # dlartg/zlartg/dlassq/zlassq came out with f2c_r4 formals while the
        # caller passed doubles, and DGBBRD/DSBTRD then produced D=0 -- the
        # dbb/dsb/svd families failed from their smallest case.
        #
        # Only KIND is folded, and only from the literal's own type: the width
        # comes from the type-mapping authority so the -i8 / -r8 flag matrix
        # stays in one place.
        if (expr.name or "").lower() == "kind" and len(expr.args) == 1:
            # The argument list holds HirCallArg wrappers, not bare expressions.
            arg = getattr(expr.args[0], "expr", None)
            if isinstance(arg, HirLiteral):
                from src.kind_defaults import kind_of_literal
                return kind_of_literal(str(arg.lit_type), int(arg.kind or 0))
        # ``SELECTED_REAL_KIND(P[,R])`` / ``SELECTED_INT_KIND(R)`` — the other
        # way the standard spells a kind parameter (``sp =
        # SELECTED_REAL_KIND(6)``).  The selection rule is kind_defaults', next
        # to the thresholds it reads, so a kind parameter resolves to the same
        # number here as it does in the parser.  Missing this branch left such
        # a PARAMETER with NO value: a kind SELECTOR naming it could not be
        # resolved, so ``CMPLX(x, y, sp)`` kept ``sp`` as a third operand and
        # was emitted against a two-argument constructor
        # (gap_cmplx_kind_name).  Every argument is evaluated (not required to
        # be a literal) so a parameter spelled through another named constant
        # resolves too — and so does the RANGE half, which is not decoration:
        # ``SELECTED_REAL_KIND(6, 300)`` is 8, not 4.
        if (expr.name or "").upper() in ("SELECTED_REAL_KIND",
                                         "SELECTED_INT_KIND") and expr.args:
            vals = [eval_kind_constant(getattr(a, "expr", None), gs, seen,
                                       renames)
                    for a in expr.args]
            if vals and vals[0] is not None:
                from src.kind_defaults import select_kind_from_precision
                return select_kind_from_precision(
                    expr.name or "", vals[0],
                    vals[1] if len(vals) > 1 else None)
        # ``SELECTED_CHAR_KIND('DEFAULT')`` — the character half of the same
        # family, answered by character-set NAME rather than by precision
        # (F2018 16.9.163).  Its argument is a CHARACTER literal, not an
        # integer, so no ``eval_kind_constant`` recursion applies: the rule
        # in ``kind_defaults`` reads the literal text directly.  Without the
        # fold the constant kept no value at all, so a declaration whose kind
        # selector names it (json-fortran's ``character(kind=json_CK)``) was
        # left untyped and its references resolved nowhere.
        if (expr.name or "").upper() == "SELECTED_CHAR_KIND" and expr.args:
            from src.kind_defaults import select_char_kind
            arg = getattr(expr.args[0], "expr", None)
            if isinstance(arg, HirLiteral):
                return select_char_kind(arg.value)
        return None
    if isinstance(expr, HirVariable):
        name = expr.name.lower()
        # A USE-rename alias is never a symbol (``use m, only: ik =>
        # json_ik``): Fortran resolves the alias to the name the MODULE
        # declares, so the dereference happens before the lookup — the same
        # authority boundary ``ExprTypeResolutionPass._symbol`` draws, read
        # from the same structure (the per-unit half of
        # ``ctx.module_rename_map``).  Without it a selector spelled with the
        # alias resolved nowhere, the enclosing conversion intrinsic stayed
        # untyped, and the generic type-bound reference it is an actual of
        # could not select its specific (gap_rename_alias_kind_selector, from
        # json-fortran's ``json_IK => IK`` re-export).
        #
        # It is applied to the expression AS THE REFERRING UNIT WROTE IT, so
        # the recursion below — which walks a symbol's OWN initializer, i.e.
        # another unit's source — drops it again.  Carrying the referrer's
        # map into that initializer would rewrite a name spelled in the
        # DEFINING unit's scope and could silently pick a different width.
        aliased = False
        if renames:
            _orig = renames.get(name)
            if _orig:
                name = _orig.lower()
                aliased = True
        if name in seen:
            return None  # circular reference
        seen.add(name)
        if aliased:
            # The alias denotes the entity its DEFINING MODULE declares, and
            # it exists only in the USE ONLY list: the referring unit's own
            # scope cannot shadow what was never imported under that
            # spelling, so a local declaration that reuses the original's
            # name is a DIFFERENT entity and must not capture the alias
            # (test_use_rename_alias_is_not_shadowed).  Resolve in the module
            # scope — the global scope — not through the local one.
            sym = gs.lookup_global(name)
        else:
            # Innermost scope first, exactly as Fortran name resolution
            # works: a unit's own PARAMETER shadows a USE-imported one of the
            # same name, and a CONTAINS child reaches its host unit's
            # PARAMETERs by host association.  Only the global scope used to
            # be consulted, so a kind parameter declared LOCALLY was
            # invisible --
            #
            #     program p
            #       use iso_fortran_env, only: real64
            #       integer, parameter :: wp = real64
            #       real(kind=wp), allocatable :: da(:)
            #
            # left ``da`` at the flag default (f2c_r4) instead of f2c_r8.
            # LAPACK's dchkdmd/zdchkdmd spell it that way, and ZLATM1 then
            # wrote doubles through a 4-byte allocation: valgrind reports
            # "Invalid write of size 8 ... 0 bytes after a block of size 40
            # alloc'd by f2c::arr<float,1>::resize", and the damage surfaced
            # later as `free(): invalid pointer` in DTREVC3 (the ddmd/zdmd
            # ctest failures).
            #
            # ``ScopedSymbolTable.lookup`` IS that per-unit resolution (unit
            # scope, host-association chain, global scope) — the same read
            # every other name resolution in the pipeline goes through, so a
            # selector cannot bind differently here than anywhere else.
            sym = (gs.lookup(name) if hasattr(gs, "lookup")
                   else gs.lookup_global(name))
        if sym is None:
            # ISO_FORTRAN_ENV kind parameters (REAL32, INT64, ...) are
            # intrinsic-module entities, not symbols: their numeric value
            # comes from the intrinsic tables.
            from src.intrinsics import intrinsic_module_kind
            return intrinsic_module_kind(name)
        if not sym.is_parameter:
            # A KIND type parameter (and a CHARACTER length type parameter)
            # must be a named constant.  A non-PARAMETER symbol whose
            # ``init_value`` is a variable initializer (e.g. ``INTEGER ::
            # N = 0``) is NOT a constant expression — resolving it here would
            # fold ``CHARACTER(N)`` / ``KIND(N)`` to the initializer value
            # and silently pick a wrong width.  Only PARAMETER symbols carry
            # a constant value (SCONTR's LSETLN vs PENTIUM_II_KIND's BYTE).
            return None
        return eval_kind_constant(sym.init_value if sym else None, gs, seen)
    return None
