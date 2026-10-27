"""Shared constant-expression evaluator for kind/length/character constants.

KIND and CHARACTER-length type parameters (``REAL(DOUBLE)``, ``CHARACTER(N)``)
can reference named constants, including USE-imported ones.  Evaluating a
constant HIR expression to its integer value is needed by BOTH analysis
passes (``KindResolutionPass``, ``CharLenResolutionPass``) and lowering
(``_intrinsic_kind_arg``).  Passes must not be imported by lowering, so the
evaluator lives here — a single authority, imported by every consumer, never
re-implemented per layer (AGENTS Rule #8).

A constant expression has TWO scalar domains, and both are answered here:

* ``eval_kind_constant`` — the INTEGER channel (kind selectors, CHARACTER
  lengths, array bounds): a literal, arithmetic over them, the kind-selection
  and model-inquiry families, and references to named constants;
* ``character_constant_value`` — the CHARACTER channel: the characters a
  constant expression denotes (F2018 10.1.12 constant expression, 7.4.4.2
  length of a named constant).  This is the answer a ``CHARACTER(LEN=*),
  PARAMETER`` needs for its LEN *and* the answer its initializer renders from.

Both channels dereference a named-constant reference the same way (the
``bind_named_constant`` helper below) so a name cannot resolve differently
between them.
"""

from __future__ import annotations
from typing import Any, List, Mapping, Optional, Protocol, Tuple

from src.hir.nodes import (
    HirLiteral, HirSymbol, HirVariable, HirUnaryOp, HirBinaryOp, HirExpr,
    HirFunctionCall, HirArrayRef,
)


class ConstantScope(Protocol):
    """The scope a constant expression resolves names through.

    Structural, because the evaluators below need exactly these two lookups
    and are asked by callers holding different things: the scoped symbol
    table the passes read, and — in the constant RENDERER, which is handed a
    table of already-rendered values rather than a symbol table — a read-only
    view over that table.  Naming the two methods here is what lets both be
    passed without either layer having to import the other's type.
    """

    def lookup(self, name: str) -> Optional[HirSymbol]:
        ...

    def lookup_global(self, name: str) -> Optional[HirSymbol]:
        ...


def _declared_extents(node: HirVariable, gs: ConstantScope,
                      seen: Optional[set] = None,
                      renames: Optional[Mapping[str, str]] = None
                      ) -> Optional[List[int]]:
    """The DECLARED extents of a named array, or ``None`` if any is not constant.

    A shape is a property of the declaration (F2018 8.5.8), and every bound of
    a named-constant array is itself a constant (19.3.1 through 10.1.12), so
    the extents are the values its ``HirDim`` bounds fold to.  The extent of a
    dimension is ``max(ub - lb + 1, 0)`` — an upper bound below the lower one
    leaves a zero-sized array (5.3.8.3), never a negative count.
    """
    name, sym = bind_named_constant(node, gs, seen if seen is not None else set(),
                                    renames)
    if sym is None or not getattr(sym, 'is_array', False):
        return None
    dims = getattr(sym, 'dimensions', None) or []
    if not dims:
        return None
    out: List[int] = []
    for d in dims:
        lo = d.lower if isinstance(d.lower, int) else (
            eval_kind_constant(d.lower_expr, gs, seen, renames)
            if d.lower_expr is not None else 1)
        hi = d.upper if isinstance(d.upper, int) else (
            eval_kind_constant(d.upper_expr, gs, seen, renames)
            if d.upper_expr is not None else None)
        if lo is None or hi is None:
            return None
        out.append(max(hi - lo + 1, 0))
    return out


def bind_named_constant(expr: HirVariable, gs: ConstantScope,
                        seen: set,
                        renames: Optional[Mapping[str, str]] = None
                        ) -> Tuple[str, Optional[HirSymbol]]:
    """Resolve a named-constant REFERENCE to ``(resolved name, symbol)``.

    The name resolution half of both constant channels, in one place: a
    USE-rename alias is dereferenced, the name is recorded in *seen* (the
    circular-reference guard), and the symbol is looked up through the SCOPED
    table — innermost scope first, exactly as Fortran name resolution works:
    a unit's own PARAMETER shadows a USE-imported one of the same name, and a
    CONTAINS child reaches its host unit's PARAMETERs by host association.

    The resolved name is returned because a caller that finds no symbol may
    still resolve the name elsewhere (``eval_kind_constant`` consults the
    intrinsic-module tables for ISO_FORTRAN_ENV kind parameters such as
    ``REAL64``, which are not symbols at all).  The symbol is returned
    UNGATED (it may be a non-PARAMETER): each channel decides whether a
    non-constant entity is an acceptable answer — neither does.
    """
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
    # the recursion in each channel — which walks a symbol's OWN
    # initializer, i.e. another unit's source — drops it again.  Carrying
    # the referrer's map into that initializer would rewrite a name spelled
    # in the DEFINING unit's scope and could silently pick a different
    # value.
    aliased = False
    if renames:
        _orig = renames.get(name)
        if _orig:
            name = _orig.lower()
            aliased = True
    if name in seen:
        return name, None  # circular reference
    seen.add(name)
    if aliased:
        # The alias denotes the entity its DEFINING MODULE declares, and
        # it exists only in the USE ONLY list: the referring unit's own
        # scope cannot shadow what was never imported under that
        # spelling, so a local declaration that reuses the original's
        # name is a DIFFERENT entity and must not capture the alias
        # (test_use_rename_alias_is_not_shadowed).  Resolve in the module
        # scope — the global scope — not through the local one.
        return name, gs.lookup_global(name)
    # Innermost scope first, exactly as Fortran name resolution works (see
    # above).  ``ScopedSymbolTable.lookup`` IS that per-unit resolution (unit
    # scope, host-association chain, global scope) — the same read every
    # other name resolution in the pipeline goes through, so a selector
    # cannot bind differently here than anywhere else.  Only the global
    # scope used to be consulted, so a kind parameter declared LOCALLY was
    # invisible (LAPACK's ``integer, parameter :: wp = real64`` left
    # ``real(kind=wp), allocatable :: da(:)`` at the flag default width).
    return name, (gs.lookup(name) if hasattr(gs, "lookup")
                  else gs.lookup_global(name))


def character_constant_value(expr: Optional[HirExpr],
                             gs: Optional[ConstantScope] = None,
                             seen: Optional[set] = None,
                             renames: Optional[Mapping[str, str]] = None
                             ) -> Optional[str]:
    """The characters a constant CHARACTER expression denotes, or None.

    THE authority for "what is the value of this CHARACTER named constant",
    asked by both halves of the ``CHARACTER(LEN=*), PARAMETER`` machinery:
    ``CharLenResolutionPass`` needs the LEN of that value (F2018 7.4.4.2: the
    length of a named constant whose length is assumed is the length of its
    value) and the PARAMETER renderers (``src/param_expr``) need the value
    itself as their C++ literal.  Both therefore agree on the value by
    construction, which is the point: a wrong length and a right value (or
    the reverse) is a silently truncated or over-long constant.

    Answered forms (F2018 10.1.12 — the shapes a CHARACTER constant
    expression actually takes in practice):

    * a CHARACTER literal — ``'ab'`` / ``"ab"`` (either quote kind, doubled
      quotes collapsed by the one payload authority in ``type_mapping``);
    * a reference to another named constant, resolved through the scoped
      symbol table (the same ``bind_named_constant`` the INTEGER channel
      uses) and followed to that constant's own initializer;
    * ``//`` concatenation of two such operands;
    * ``CHAR``/``ACHAR`` — the intrinsic family whose result the standard
      states as ONE character, identified by the LEN entry
      ``intrinsics.CHARACTER_RESULT_INTRINSICS`` records for it (keyed on the
      FORTRAN name, so a change to the runtime spelling cannot silently kill
      this branch) and whose value is its first argument's integer value —
      for a code of the DEFAULT character set (see ``_is_default_char_code``;
      a code outside it has no representation this fold can state).

    Returns None for every other expression — an unknown call, an intrinsic
    whose length is not a compile-time constant, a non-constant symbol, or a
    CHARACTER-kind code outside the 0..255 range this fold can state exactly.
    Callers keep their loud fallback; a guess here would be a silently wrong
    constant.

    *gs* is the scoped symbol table a named-constant REFERENCE resolves
    through.  It may be None — the AST→HIR bridge asks this question while
    building the HIR, before any symbol table exists — and a reference then
    answers None rather than pretending to resolve: only a self-contained
    value (a literal, a concatenation of them, ``ACHAR``) has an answer at
    that point, and a value naming a sibling constant is the later pass's job.
    """
    if seen is None:
        seen = set()
    if expr is None:
        return None
    if isinstance(expr, HirLiteral):
        if (expr.lit_type or "").upper() != "CHARACTER":
            return None
        from src.type_mapping import character_literal_payload
        text = character_literal_payload(expr.value)
        # Not a quoted literal — the value is already the text (a
        # caller-rendered payload), the historical reading of the field.
        return str(expr.value if expr.value is not None else "") \
            if text is None else text
    if isinstance(expr, HirVariable):
        if gs is None:
            return None
        name, sym = bind_named_constant(expr, gs, seen, renames)
        if sym is None or not sym.is_parameter:
            # Only a named constant carries a value: an initialized VARIABLE
            # (``CHARACTER(3) :: c = 'abc'``) is not a constant expression,
            # and folding it would give a PARAMETER a value its source never
            # fixed.
            return None
        return character_constant_value(sym.init_value, gs, seen)
    if isinstance(expr, HirBinaryOp):
        if (expr.op or "").strip() != "//":
            return None
        # Each operand gets its OWN copy of the resolution path: the two are
        # siblings, not a chain, so a constant named by both is two
        # references, not a cycle (``A//A`` is legal, and sharing the set made
        # the second visit look circular and lost the whole expression).
        left = character_constant_value(expr.left, gs, set(seen), renames)
        if left is None:
            return None
        right = character_constant_value(expr.right, gs, set(seen), renames)
        if right is None:
            return None
        return left + right
    if isinstance(expr, HirFunctionCall):
        from src.intrinsics import CHARACTER_RESULT_INTRINSICS
        name = (expr.name or "").upper()
        # ``REPEAT(string, ncopies)`` (F2018 16.9.163) is the one member of
        # this family whose result states BOTH its characters and their count
        # as constants over its arguments: the value is ``ncopies`` copies of
        # ``string``.  It is what the LEN of a ``CHARACTER(LEN=*), PARAMETER``
        # most often is in practice (``character(len=*), parameter :: q =
        # repeat('a', n*n)``), and answering it here is what keeps the LEN and
        # the value on ONE authority: the length of such a constant is its
        # value's length (F2018 7.4.4.2), so a length this fold cannot state
        # silently declares a zero-length constant (measured: ``fstring<0> q =
        # f2c::repeat("a", 9)``, whose assignment truncates to nothing).
        # Both halves are the sub-folds the rest of this function already
        # uses — the string through this CHARACTER channel, the count through
        # the INTEGER one — so a named constant in either position resolves.
        if name == "REPEAT":
            if gs is None or len(expr.args) != 2:
                return None
            text = character_constant_value(
                getattr(expr.args[0], "expr", None), gs, set(seen), renames)
            count = eval_kind_constant(
                getattr(expr.args[1], "expr", None), gs, set(seen), renames)
            if text is None or count is None or count < 0:
                return None
            return text * count
        # Only the family whose LEN the standard fixes as a COMPILE-TIME
        # constant (an INTEGER entry: CHAR/ACHAR → 1) is a CHARACTER literal
        # here.  A ``None`` entry (TRIM/ADJUSTL) states its length as an
        # expression over its arguments, which this fold does not model;
        # answering it would need that rule, not a guess.
        if CHARACTER_RESULT_INTRINSICS.get(name) != 1 or not expr.args:
            return None
        # The code is an INTEGER constant expression over the argument, so it
        # is read through the other channel — which needs the scope a named
        # operand would resolve through, and answers None when there is none.
        if gs is None:
            return None
        code = eval_kind_constant(getattr(expr.args[0], "expr", None), gs,
                                  seen, renames)
        if code is None or not _is_default_char_code(code):
            return None
        return chr(code)
    return None


def _is_default_char_code(code: int) -> bool:
    """True when *code* is a character of the DEFAULT character set this
    runtime's C++ ``char`` can hold.

    Bounded at 127 — the ASCII repertoire.  A code above it (an EBCDIC-ish or
    extended-ASCII constant such as ``ACHAR(233)``) has no representation this
    fold can state: the value here is a Python STRING, and Python strings are
    text, so a code above 127 would be written out as its multi-byte UTF-8
    encoding — a two-byte value in a one-character constant, which both
    mis-sizes the object and corrupts ``ICHAR`` (measured: 195 where gfortran
    answers 233).  Answering nothing keeps the pre-existing path for such a
    constant instead of replacing it with a silently wrong one.
    """
    return 0 <= code <= 127


def _reduction_over_zero_size(expr: HirFunctionCall, gs: ConstantScope,
                              seen: Any, renames: Any,
                              maximum: bool) -> Optional[int]:
    """``MINVAL``/``MAXVAL`` over an array of size ZERO, or None.

    F2018 16.9.134 Case (iii) (MINVAL) and 16.9.128 Case (iii) (MAXVAL) state
    the value for a zero-size ARRAY — the positive / negative number of the
    largest magnitude the type supports.  Those are ``HUGE(X)`` and
    ``-HUGE(X)-1`` for an INTEGER, which the model table already holds.

    Only a size that is PROVABLY zero answers.  A non-empty constructor, a
    named array with a non-zero extent, or anything this fold cannot
    enumerate returns None and leaves the caller's previous behaviour.
    """
    from src.hir.nodes import (HirArrayConstructor as _HAC,
                               HirImpliedDo as _HID, HirLiteral as _HL)
    from src.param_expr import _MODEL_BY_TYPE, _element_type_name_of_constructor

    arg = getattr(expr.args[0], 'expr', None)
    if not isinstance(arg, _HAC):
        return None
    # Every element must either be an implied-DO with a provably EMPTY range,
    # or the constructor must have no elements at all.
    for e in (arg.elements or []):
        if isinstance(e, _HID):
            if not _implied_do_is_empty(e, gs, seen, renames):
                return None
            continue
        return None            # a real element: the array has size >= 1
    _tname = _element_type_name_of_constructor(
        arg, getattr(gs, 'type_flags', None))
    model = _MODEL_BY_TYPE.get(_tname)
    if model is None or 'HUGE' not in model:
        return None
    if not (_tname.startswith('f2c_i') or _tname.startswith('f2c_r')):
        return None            # CHARACTER / LOGICAL have their own rules
    huge = model['HUGE']
    return int(-huge - 1) if maximum else int(huge)


def _implied_do_is_empty(e: Any, gs: ConstantScope, seen: Any,
                         renames: Any) -> bool:
    """Whether an implied-DO's trip count is a compile-time ZERO.

    F2018 9.5.2.4: the body runs once per value of the do-variable in the
    range, so an empty range contributes nothing — which is what makes
    ``[(1,i=1,0)]`` a ZERO-LENGTH array.
    """
    start = eval_kind_constant(getattr(e, 'start', None), gs, seen, renames)
    end = eval_kind_constant(getattr(e, 'end', None), gs, seen, renames)
    if start is None or end is None:
        return False
    step = (eval_kind_constant(getattr(e, 'step', None), gs, seen, renames)
            if getattr(e, 'step', None) is not None else 1)
    if step is None or step == 0:
        return False
    return start > end if step > 0 else start < end


def eval_kind_constant(expr: Optional[HirExpr],
                       gs: ConstantScope,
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
    authority ``hir.proc_owner.resolve_rename`` and ``ExprTypeResolutionPass``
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
        # Each operand gets its OWN copy of the resolution path: the two are
        # SIBLINGS, not a chain, so a constant named by both is two
        # references, not a cycle.  This is the same rule the CHARACTER
        # channel's ``//`` branch states below, and it is what makes the
        # ordinary specification expression ``X*X`` fold (``character(len=*),
        # parameter :: q = repeat('a', n*n)``).  Shared, the ``seen`` guard
        # added by the left operand made the right one look circular and the
        # whole expression unstateable.  A genuine cycle is still caught:
        # ``a = a*1`` records ``a`` in the set its own initializer's operands
        # inherit, so the nested reference answers None as before.
        left = eval_kind_constant(expr.left, gs, set(seen), renames)
        right = eval_kind_constant(expr.right, gs, set(seen), renames)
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
        # ``MINVAL`` / ``MAXVAL`` over an array of size ZERO.  F2018 16.9.134
        # Case (iii) fixes MINVAL's answer at "the positive number of the
        # largest magnitude supported by the processor for numbers of the
        # type and kind type parameter of ARRAY", and 16.9.128 Case (iii)
        # fixes MAXVAL's at the negative counterpart.  For an INTEGER that is
        # ``HUGE(1)`` and ``-HUGE(1)-1``; the model table already states both
        # (``kind_defaults``/``param_expr`` read the same numbers), so they
        # are not restated here.
        #
        # Without this the call stayed unfolded and a DECLARATION it bounded
        # fell through to the "deferred extent" placeholder ``"0"``:
        # ``character(0) :: h4(1:minval([(1,i=1,0)],1))`` became a length-0
        # array where the standard makes it one of HUGE(1) ZERO-BYTE
        # elements.  gfortran answers the standard's value (measured on 15.2
        # at both widths: 2147483647 and 9223372036854775807).
        if (expr.name or "").upper() in ("MINVAL", "MAXVAL") and expr.args:
            _red = _reduction_over_zero_size(
                expr, gs, seen, renames,
                maximum=(expr.name or "").upper() == "MAXVAL")
            if _red is not None:
                return _red
        if (expr.name or "").lower() == "size" and len(expr.args) == 1:
            _arg = getattr(expr.args[0], "expr", None)
            if isinstance(_arg, HirVariable):
                _a = intrinsic_module_kind_array(_arg.name or "")
                if _a is not None:
                    return len(_a)
                # SIZE of a NAMED ARRAY is the product of its DECLARED
                # extents (F2018 16.9.168), so it is a constant whenever every
                # bound is — and a bound of a named-constant array is itself
                # constant (19.3.1 through 10.1.12):
                # ``double precision, parameter :: y(size(specStr))`` with
                # ``character(*), parameter :: specStr(1)`` is ONE element.
                # Without this the bound stayed a "runtime" shape and the
                # constant was declared as a raw C array whose size C++
                # cannot fold (measured: gap_dg_parameter_array_ref_1).
                _dims = _declared_extents(_arg, gs)
                if _dims is not None:
                    _total = 1
                    for _d in _dims:
                        _total *= _d
                    return _total
        # ``SIZE(array, DIM)``: the one declared extent that dimension selects
        # — the same fact, sliced (F2018 16.9.168).
        if (expr.name or "").lower() == "size" and len(expr.args) == 2:
            _arg = getattr(expr.args[0], "expr", None)
            if isinstance(_arg, HirVariable):
                _dims = _declared_extents(_arg, gs)
                _dim = eval_kind_constant(getattr(expr.args[1], "expr", None),
                                          gs, seen, renames)
                if _dims is not None and _dim is not None \
                        and 1 <= _dim <= len(_dims):
                    return _dims[_dim - 1]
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
            # ``KIND(<intrinsic call that STATES its result kind>)`` — the
            # KIND= of an inquiry IS its result's kind type parameter
            # (F2018 16.9.109 for SIZE, 16.9.45 for COUNT), so the question
            # is answered by that selector rather than by any default.  The
            # literal branch above cannot see it: the argument is a CALL, and
            # this evaluator works on syntax alone (it has no cpp_type to
            # read).  Reading the selector here keeps the answer where the
            # syntax is — measured: gap_dg_zero_sized_8's
            # ``kind(count(z>0, kind=1))`` folded to 4, the file default.
            if isinstance(arg, HirFunctionCall):
                _kw = {str(n).lower(): _i
                       for (n, _i) in (getattr(arg, 'keyword_args', None) or ())}
                if "kind" in _kw:
                    _kargs = list(getattr(arg, 'args', None) or [])
                    if 0 <= _kw["kind"] < len(_kargs):
                        return eval_kind_constant(
                            getattr(_kargs[_kw["kind"]], 'expr', None),
                            gs, seen, renames)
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
        # ``MERGE(TSOURCE, FSOURCE, MASK)`` — the result is TSOURCE where
        # MASK is true and FSOURCE where it is false, and its type is that of
        # FSOURCE (F2018 16.9.117).  A constant MASK therefore SELECTS one of
        # the two sources rather than combining them, which makes the call a
        # constant expression whenever the selected source is one — the same
        # standing ``KIND`` and the SELECTED_*_KIND family above already have
        # in this channel.
        #
        # Only a SCALAR logical MASK selects: an array MASK makes the result
        # an array, and this channel answers a scalar integer.  A source that
        # is not an integer (``merge('a','b',.true.)``, whose result type is
        # CHARACTER) answers None for the same reason — never a folded 0.
        #
        # Without this arm a DIMENSION written
        # ``integer, parameter :: karray(merge(3,7,.true.):merge(3,7,.false.))``
        # had no compile-time bounds at all: its two extents rendered as
        # runtime expressions over an array the declaration had not shaped,
        # so ``size``/``lbound``/``ubound`` of it folded to a one-element
        # object and the program's own assertion failed
        # (gap_dg_pr82314: expected l=3, u=7, i=5).
        if (expr.name or "").upper() == "MERGE" and len(expr.args) >= 3:
            _mask = getattr(expr.args[2], "expr", None)
            if isinstance(_mask, HirLiteral) \
                    and str(_mask.lit_type).upper() == "LOGICAL":
                # MERGE picks TSOURCE on a true mask, FSOURCE otherwise.
                _pick = 0 if _mask.value else 1
                return eval_kind_constant(
                    getattr(expr.args[_pick], "expr", None), gs, seen, renames)
        return None
    if isinstance(expr, HirVariable):
        name, sym = bind_named_constant(expr, gs, seen, renames)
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
        return eval_kind_constant(sym.init_value, gs, seen)
    if isinstance(expr, HirArrayRef) and expr.name:
        # ``i2(1)`` where i2 is a PARAMETER array — F2018 7.1.11 makes such a
        # named constant an allowed constant expression, and it is how a kind
        # selector is spelled here.  The symbol's ``init_value`` is the array
        # constructor its declaration stated (the same authority the scalar
        # case above reads), so the element is that constructor's element at
        # the stated subscript.  Without this branch the selector resolved to
        # nothing, so the enclosing conversion intrinsic kept the second
        # operand and emitted ``static_cast<T>(x, selector)`` — a C++ COMMA
        # expression, which compiles to the wrong value (measured:
        # gap_dg_parameter_array_element_2's ``int(0, i2(1))``).
        from src.hir.nodes import HirVariable as _HVa
        from src.hir.nodes import HirArrayConstructor as _HACa
        _name, _syma = bind_named_constant(
            _HVa(name=expr.name), gs, seen, renames)
        if _syma is None or not _syma.is_parameter:
            return None
        _init = _syma.init_value
        if not isinstance(_init, _HACa):
            # A PARAMETER ARRAY declared with a SCALAR initializer
            # (``integer, parameter :: a(2) = 2``) has that value in EVERY
            # element — the scalar expansion of F2018 C.10.1, equivalently
            # ``(/ (2, i=1,2) /)``.  Requiring a constructor here made
            # ``a(1)`` unstateable, so an extent spelled from it stayed a
            # "runtime fact" (measured: gap_dg_pr91661's ``b(a(1))`` — a raw
            # C array with a non-constant size).  A non-array symbol is not
            # this case: ``x(1)`` on a scalar names nothing.
            if not getattr(_syma, 'is_array', False) \
                    or not getattr(_syma, 'dimensions', None):
                return None
        if len(expr.indices) != 1:
            return None
        _idx = eval_kind_constant(expr.indices[0], gs, set(seen), renames)
        if _idx is None or _idx < 1:
            return None
        if isinstance(_init, _HACa):
            if _idx > len(_init.elements):
                return None
            return eval_kind_constant(_init.elements[_idx - 1], gs, set(seen),
                                      renames)
        return eval_kind_constant(_init, gs, set(seen), renames)
    return None
