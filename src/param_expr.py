"""
HIR constant-expression → C++ literal rendering (single authority).

Renders a compile-time Fortran constant expression (a PARAMETER initializer,
or any HIR expression that must fold to a C++ literal) to C++ literal text.
Two passes previously owned divergent copies of this logic:

* ``ParamCollectPass`` — full coverage (scalar literals, constant
  binary/unary arithmetic, intrinsic calls via ``FORTRAN_INTRINSIC_TO_C``,
  HOLLERITH) — used for file-scope PARAMETER definitions;
* ``ModuleUsePass._hir_param_init_to_cpp`` — scalar literals + unary minus
  only — used to inline USE-imported module PARAMETER constants at consumer
  use sites.  That narrower scope silently dropped any module PARAMETER whose
  initializer was an intrinsic call (e.g. ``CHAR(13)``), leaving the consumer
  with a bare, undeclared reference.

Both now delegate here so the two paths can never diverge on what a constant
expression renders to.

The module lives at ``src/`` top level (like ``intrinsics.py`` /
``type_mapping.py``) because it is shared across the passes/lowering layer
boundary: ``passes/`` must not import from ``lowering/`` (architecture guard
``test_passes_never_imports_lowering``) and ``lowering/`` must not import
from ``passes/``, so the shared renderer sits in the common layer.

Rendering is best-effort: an expression that is not a compile-time constant
returns ``None`` (never a wrong constant — the caller keeps its historical
fallback, which fails loudly instead of emitting an incorrect value).
``param_values`` carries already-resolved named constants (name → rendered
literal) for ``HirVariable`` folding, mirroring ParamCollectPass' internal
constant table.

Three handlers below say what a constant expression of the CHARACTER domain
renders to, and all three ask ``hir.const_expr`` — the HIR's own constant
authority — rather than deriving it from the rendered text of their operands:

* ``_resolve_binary`` — the ``//`` concatenation operator.  Its operands are
  evaluated as a CHARACTER constant expression first; the numeric fold is
  only the other domain's operator set (``//`` is not in it);
* ``_resolve_call`` — the one-character family (``CHAR``/``ACHAR``), whose
  LEN ``intrinsics.CHARACTER_RESULT_INTRINSICS`` fixes at compile time.  The
  call has a single ``static_cast<char>`` lowering for a runtime argument,
  but as a CONSTANT it has a character's text, which is what a ``//`` needs;
* ``_literal_to_cpp`` — a CHARACTER literal's C++ text, with the characters
  read through the one payload authority ``type_mapping`` owns.
"""

from __future__ import annotations

import math
import re
from fractions import Fraction
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple, Union

from src.hir.nodes import (
    HirLiteral, HirSymbol, HirVariable, HirBinaryOp, HirUnaryOp,
    HirFunctionCall, HirArrayConstructor, HirImpliedDo, HirMemberAccess,
    HirSubstringRef, HirArrayRef, HirExpr, HirCallArg,
)
from src.intrinsics import FORTRAN_INTRINSIC_TO_C
from src.type_mapping import (TypeMappingFlags, literal_to_cpp,
                              split_literal_kind_suffix)


# The literal spellings a rendered constant VALUE may take.  Only these are
# turned back into HIR literals (see ``_value_text_literal``).
_INT_TEXT_RE = re.compile(r"^[+-]?\d+$")
_REAL_TEXT_RE = re.compile(
    r"^[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eEdD][+-]?\d+)?[LlDd]?$")


# ── The numeric MODEL, as VALUES ──────────────────────────────────
# RADIX/DIGITS/PRECISION/RANGE/MINEXPONENT/MAXEXPONENT answer a property of
# their ARGUMENT's type, and a constant expression needs the VALUE of that
# answer: `2.0**ceiling((minexponent(0._wp) - 1) * 0.5_wp)` is a number the
# source already fixed, not a runtime computation.
#
# Leaving the call in place is wrong twice over.  It cannot be folded (no
# operator can consume a call), so `_resolve_binary` returns None, the
# initializer renders empty, and param_collect_pass drops the whole
# PARAMETER — the half of LAPACK's BLAS whose constants hit this
# (`'tbig' was not declared in this scope`).  And a call asks the RUNTIME
# for the type its C++ argument happens to have, which need not be the
# argument's Fortran type: `0._wp` renders as the double literal `0.`, so
# `f2c::model_minexponent(0.)` answers -1021 where the source, a
# single-precision constant, means -125.
#
# These are the values `std::numeric_limits<T>` holds at the two widths the
# runtime supports — the numbers src/runtime/intrinsics.h answers and
# tests/runtime/model_inquiry_intrinsics.cpp pins against gfortran.
# tests/unit/test_module_param_model_inquiry_inlined.py pins THIS fold against
# the same reference end-to-end, so either side drifting from gfortran fails
# loudly instead of silently mis-scaling a norm.
#
# A REAL entry also carries EPSILON/TINY/HUGE — the model's own values, in the
# same three lines of <limits> the runtime helpers wrap.  HUGE is on the
# INTEGER side as well: 16.9.98 gives its argument as "integer or real", so
# that entry carries ``2**DIGITS - 1`` for the same reason.  They belong HERE
# with the properties because the two are the same fact asked two ways, and
# because the VALUE channel is what an arithmetic operator needs: this fold
# answers what an expression EQUALS, and a call that stays a call equals
# nothing, which is how the whole named constant came to render empty and be
# dropped (see ``_value_of``).
#
# Keyed by the ARGUMENT's resolved C++ type name.  A type this table does not
# know — an unresolved type, or r16 — must keep the call rather than answer
# for the wrong model.
#
# INTEGER is in the table because RANGE/DIGITS/RADIX take an INTEGER argument
# as well (F2018 16.9.166: ``RANGE(INTEGER(k) or REAL(k) or COMPLEX(k))``), and
# such an initializer is a legal named constant — gfortran accepts
# ``INTEGER, PARAMETER :: n = RANGE(dummy) + 2`` and answers from the DUMMY's
# declared kind, literal argument or not (measured, ``-fdefault-integer-8``
# included: 9 for INTEGER(4), 18 for INTEGER(8)).
#
# An integer's model is NOT ``std::numeric_limits`` for RANGE: an integer
# ``max_exponent10`` is 0, so the runtime's ``max_exponent10 - 1`` answers -1
# where the model says 9 (see ``model_range`` in runtime/intrinsics.h).  By
# definition RANGE(X) is the largest r with 10**r representable, i.e. the
# largest r with ``10**r <= 2**p - 1``; computing it here in exact integer
# arithmetic keeps every width exact (float ``p * log10(2)`` would sit ~0.04
# from an integer boundary at p = 63).  MINEXPONENT/MAXEXPONENT are
# deliberately absent: they have no INTEGER model, and gfortran rejects the
# call, so the fold must refuse it rather than invent an answer.
def _integer_model(width: int) -> Dict[str, Union[int, float]]:
    """The INTEGER model at *width* bytes: RADIX / DIGITS / RANGE / HUGE.

    HUGE belongs to this model too.  F2018 16.9.98 gives its argument as
    "integer or real" and its result as ``r**q - 1`` for an integer X (and
    ``(1 - b**-p) * b**emax`` for a real one), so leaving it out of this table
    did not merely leave the inquiry unfolded — it sent the call down the
    generic renderer, which typed the operand by the C++ literal's own width
    and answered the 32-bit model for every integer argument.  Measured:
    ``integer(8), parameter :: a = huge(0_8)`` rendered ``f2c::huge(0)`` and
    printed 2147483647 where gfortran answers 9223372036854775807.
    """
    p = 8 * width - 1          # DIGITS(INTEGER(k)) = 8*k - 1 significant bits
    r = 0
    while 10 ** (r + 1) <= 2 ** p - 1:
        r += 1
    return {"RADIX": 2, "DIGITS": p, "RANGE": r, "HUGE": (2 ** p) - 1}


def _real_model(digits: int, precision: int, range_: int,
                minexponent: int, maxexponent: int
                ) -> Dict[str, Union[int, float]]:
    """The REAL model at a width: the inquiries, and the values they imply.

    RADIX/DIGITS/PRECISION/RANGE/MINEXPONENT/MAXEXPONENT are the model's
    PROPERTIES; EPSILON/TINY/HUGE are the same model read as VALUES (F2018
    16.9.83/16.9.198/16.9.93), which is why they are derived here rather than
    listed — ``std::numeric_limits<T>::epsilon()`` is ``b**(1-p)``, ``tiny()``
    is ``b**(emin-1)`` and ``huge()`` is ``(1 - b**(-p)) * b**emax``, the same
    three expressions the runtime's ``f2c::epsilon``/``tiny``/``huge``
    evaluate.  Deriving them keeps one statement of the model instead of a
    second list that can drift from it.

    The values are computed in EXACT rational arithmetic and only then rounded
    once to the nearest double, so the result is the correctly-rounded value
    the C++ type would hold (``Fraction`` keeps ``b**maxexponent`` — an
    integer far beyond ``2**1024`` — exact until the single final division).
    """
    eps = Fraction(1, 2 ** (digits - 1))                    # b = RADIX = 2
    tiny = Fraction(1, 2 ** (1 - minexponent))
    # HUGE is (1 - b**-p) * b**emax, with the b**-p term — NOT the epsilon
    # above, which is b**(1-p), one bit larger.  Using epsilon here answers one
    # ulp low (2**53-2 where the model's largest value is 2**53-1 at emax).
    huge = (1 - Fraction(1, 2 ** digits)) * (2 ** maxexponent)
    return {"RADIX": 2, "DIGITS": digits, "PRECISION": precision,
            "RANGE": range_, "MINEXPONENT": minexponent,
            "MAXEXPONENT": maxexponent,
            "EPSILON": float(eps), "TINY": float(tiny), "HUGE": float(huge)}


_MODEL_BY_TYPE: Dict[str, Dict[str, Union[int, float]]] = {
    **{f"f2c_i{w}": _integer_model(w) for w in (1, 2, 4, 8, 16)},
    "f2c_r4": _real_model(digits=24, precision=6, range_=37,
                          minexponent=-125, maxexponent=128),
    "f2c_r8": _real_model(digits=53, precision=15, range_=307,
                          minexponent=-1021, maxexponent=1024),
}
# Every inquiry the table answers.  The REAL-valued members (EPSILON / TINY /
# HUGE) are the SAME model read as a value rather than as a property, which is
# why they live in this one table: `f2c::epsilon(T)` in the runtime is
# ``std::numeric_limits<T>::epsilon()``, and the table above is that same
# `numeric_limits` read at the two widths.  Answering them HERE — for the
# ARGUMENT's type, through ``_literal_model_type`` — is what keeps a constant
# `100*epsilon(1.0d0)` from being (a) unrenderable, because a call is not a
# numeral an operator can consume, and (b) resolved by C++ overload
# resolution, which asks for the type the rendered C++ literal happens to have
# rather than the type the source meant: a single-precision ``epsilon(1.0)``
# renders ``1.0`` (a C++ double) and answered 2.22e-16 where the source means
# 1.19e-7.
_MODEL_INQUIRIES = frozenset(
    {"RADIX", "DIGITS", "PRECISION", "RANGE", "MINEXPONENT", "MAXEXPONENT",
     "EPSILON", "TINY", "HUGE"})

# Intrinsics whose RESULT VALUE is a function of their argument's VALUE, so
# a constant expression can be folded through them.  Only the FIRST
# argument carries the value: the rest are KIND selectors, a compile-time
# choice the declaration has already made — ``REAL(A, KIND)``,
# ``INT(A, KIND)``, ``CEILING(A, KIND)`` all return A converted, whatever
# the selector names (F2018 16.9.163).  Demanding a value for the selector
# would fail on exactly the LAPACK shape this fold exists for, because a
# kind selector is usually a named PARAMETER (``wp``) whose rendered form is
# a model inquiry (``f2c::kind(1.e0)``) and therefore has no value to read.
_VALUE_OF_FIRST_ARG: Dict[str, Any] = {
    "REAL": float, "DBLE": float, "SNGL": float, "FLOAT": float,
    "INT": int, "ABS": abs, "CEILING": math.ceil, "FLOOR": math.floor,
}
_VALUE_OF_ALL_ARGS: Dict[str, Any] = {"MAX": max, "MIN": min}


def _numeral_value(text: Any) -> Optional[Union[int, float]]:
    """The numeric value of an already-rendered constant, or None.

    A named constant's entry in ``param_values`` is the C++ text it rendered
    to — an integer literal (``6``), a real literal (``2.5E0``) or a call
    (``f2c::kind(1.e0)``).  Only the literal forms carry a value; a call is
    not a numeral and must not be guessed at, so it reports None and the
    caller keeps its loud fallback.
    """
    s = str(text).strip()
    if not s:
        return None
    try:
        return int(s)
    except ValueError:
        pass
    try:
        return float(s)
    except ValueError:
        return None


def inline_named_constants(expr: Optional[HirExpr],
                           decls: Mapping[str, HirExpr],
                           seen: Optional[set] = None) -> Optional[HirExpr]:
    """*expr* with every named-constant reference replaced by its own initializer.

    A named constant's VALUE is its declaration (F2018 19.3.1), and that value
    is stated in the DEFINING scope: ``nlen = nprec + ndigits + 6`` means the
    ``nprec``/``ndigits`` that module declares, whatever the referring unit
    happens to bind to those spellings.  A consumer that inlines the constant
    therefore cannot ship the expression as written — it would re-resolve those
    names in ITS OWN scope, and a local declaration (or a USE-ONLY list that
    imports nothing but the outer name) silently picks a different value or
    none at all.

    This is the resolution half of that rule: the expression is returned with
    every constant reference replaced by that constant's own initializer,
    recursively, until only literals, intrinsics and operators remain — a
    NAME-FREE expression, which the consumer can lower in any scope and get
    the defining module's value.

    *decls* maps ``name_lower`` → that scope's constant initializer (the
    DEFINING scope's declarations, private ones included: they are operands of
    an exported constant, not exports themselves).  Returns ``None`` —
    refusing the whole constant — when a reference is not a constant of that
    scope (its value cannot be stated without resolving a foreign name) or
    when the references form a cycle.
    """
    if expr is None:
        return None
    _seen = set() if seen is None else seen
    if isinstance(expr, HirVariable):
        name = expr.name.lower()
        if name in _seen:
            return None                      # circular reference
        inner = decls.get(name)
        if inner is None:
            return None                      # not a constant of that scope
        return inline_named_constants(inner, decls, _seen | {name})
    if isinstance(expr, HirBinaryOp):
        left = inline_named_constants(expr.left, decls, _seen)
        right = inline_named_constants(expr.right, decls, _seen)
        if left is None or right is None:
            return None
        from dataclasses import replace
        return replace(expr, left=left, right=right)
    if isinstance(expr, HirUnaryOp):
        operand = inline_named_constants(expr.operand, decls, _seen)
        if operand is None:
            return None
        from dataclasses import replace
        return replace(expr, operand=operand)
    if isinstance(expr, HirFunctionCall):
        from dataclasses import replace
        from src.hir.nodes import HirCallArg
        # ``args`` carries whichever shape the parser produced: ``HirCallArg``
        # wrappers on the ABI-annotated paths, bare expressions on the others
        # (the same tolerance every other argument reader here has — see
        # ``_nth_int_arg``), so the list is typed as the union it really is.
        args: List[Any] = []
        for a in expr.args:
            inner = inline_named_constants(
                a.expr if isinstance(a, HirCallArg) else a, decls, _seen)
            if inner is None:
                return None
            args.append(replace(a, expr=inner)
                        if isinstance(a, HirCallArg) else inner)
        return replace(expr, args=args)
    if isinstance(expr, HirMemberAccess):
        from dataclasses import replace
        # ``X%c`` is a reference to X as much as ``X`` alone is, so its
        # PART-REF is reduced the same way — ``p%c`` with ``p`` a named
        # constant becomes ``T(...)%c``, which is the shape the fold can
        # bind a component's value from (``_resolve_member_access``).
        # Returning the node untouched (the fall-through below) handed back
        # an expression that still NAMES a constant while claiming to be
        # name-free, so the caller's fold saw a bare name it could not
        # resolve and reported a legal constant as unfoldable.
        target = inline_named_constants(expr.target, decls, _seen)
        if target is None:
            return None
        return replace(expr, target=target)
    return expr


def _param_lookup(param_values: Optional[Dict[str, str]], name: str,
                  renames: Optional[Mapping[str, str]]) -> Optional[str]:
    """Look *name* up in a named-constant table, following a USE-rename alias.

    An alias is never a symbol: ``use m, only: json_ck => CK`` binds the local
    spelling ``json_ck`` to the entity ``m`` declares as ``CK``.  A constant
    expression may spell either one, and the table it is folded against may be
    keyed by either:

    * the DECLARED spelling — a constant whose declaring module is converted in
      the same run lands in the file's constant table under the name that
      module declared (``ParamCollectPass``, and ``converted_exports`` for a
      re-export chain), so an initializer spelled with the alias
      (``integer, parameter :: body_value = json_ck``) misses a table holding
      only ``CK`` — the base case of
      gap_use_rename_alias_in_contained_subroutine, where ``body_value``
      folded to an EMPTY initializer;
    * the LOCAL spelling — a USE-imported constant is seeded under the name the
      importing unit wrote (``seed_param_values_from_imports``).

    The lookup therefore tries the LOCAL spelling FIRST and the DECLARED one
    only as a fallback.  Order matters and is not merely a preference: the
    declared name belongs to the USEd module's scope, so a different entity of
    that name in the REFERRING unit (a local ``CK = 9`` beside the import, or a
    sibling declaration in the same file's table) must not capture the alias —
    rewriting the alias to its target before the lookup did exactly that, and
    silently folded the wrong constant.  A caller with no unit context passes
    ``renames=None``, which is the historical single-spelling lookup.

    *renames* is the REFERRING unit's half of ``ctx.module_rename_map`` — the
    same authority ``hir.proc_owner.resolve_rename``, ``ExprTypeResolutionPass._symbol``
    and ``src/hir/const_expr.eval_kind_constant`` dereference.

    A name neither spelling answers may still be a constant: an
    intrinsic-module KIND parameter (``ISO_FORTRAN_ENV`` ``INT64``, ...) is an
    INTEGER named constant whose value is the processor's kind number (F2018
    16.10.2), and it is declared in no Fortran source — so no constant table
    and no symbol table holds it.  It is read from
    ``intrinsic_module_kind_value``, the one place those numbers are put in
    value form (the reference lowering reads the same helper), so a name
    cannot fold to one value in an initializer and lower to another in an
    expression.
    """
    if name:
        if param_values:
            if name in param_values:
                return param_values[name]
            if renames:
                declared = renames.get(name)
                if declared and declared in param_values:
                    return param_values[declared]
        from src.intrinsics import intrinsic_module_kind_value
        kind = intrinsic_module_kind_value(name)
        if kind is not None:
            return kind[1]
    return None


def _literal_value(expr: HirLiteral) -> Optional[Union[int, float]]:
    """The numeric value of a scalar literal, or None (CHARACTER/COMPLEX).

    The KIND suffix is stripped through the same authority the REAL branch
    uses.  An integer literal's ``value`` is its SOURCE text, so ``2_8`` is
    plain ``2`` with kind 8 — reading it whole gives 28, which would fold
    ``2_8 + 1`` to ``29``.  (The previous text-parsing fold returned None
    there, so this is a case where the value channel must be at least as
    careful as the rendering it replaced.)
    """
    lit_type = (expr.lit_type or "").upper()
    if lit_type == "INTEGER":
        text, _kind = split_literal_kind_suffix(str(expr.value).strip())
        v = _numeral_value(text)
        return int(v) if isinstance(v, float) and v.is_integer() else v
    if lit_type in ("REAL", "DOUBLE"):
        return _numeral_value(split_literal_kind_suffix(str(expr.value))[0])
    return None


def _same_type_class(lit: HirLiteral, cpp_type: Optional[Any]) -> bool:
    """True when *cpp_type* denotes the same Fortran CLASS as *lit*.

    The only question the DECLARATION can answer about a literal ARGUMENT is
    asked here (``_literal_model_type``), and only when the build's flags are
    unavailable: a literal of another class was never the declaration's kind,
    so ``INTEGER, PARAMETER :: n = PRECISION(1.0) + 6`` asks the REAL model
    for ``1.0`` — answering from the INTEGER declaration gave either no fold
    at all (PRECISION is not in an integer's model) or a silently wrong one
    (DIGITS is 24 for REAL and 31 for INTEGER).

    Class, not width: this is the coarse "same kind of thing" test the
    flagless fallback needs, and it is all it can honestly claim — the width
    of a default-kind literal is the BUILD's, which is what ``flags`` is for.
    """
    if cpp_type is None:
        return False
    from src.cpp_ir.cpp_types import is_integer_cpp_type
    lit_integer = (lit.lit_type or "").upper() in ("INTEGER", "LOGICAL")
    return is_integer_cpp_type(cpp_type) == lit_integer


def _literal_model_type(inner: HirLiteral,
                        target_cpp_type: Optional[Any],
                        flags: Optional[TypeMappingFlags]) -> Optional[Any]:
    """The C++ type naming the MODEL a literal ARGUMENT of a model inquiry has.

    The literal's OWN type is the authority, and ``literal_cpp_type`` is the
    rule that states it — the same rule ``ExprTypeResolutionPass`` writes onto
    ``HirLiteral.cpp_type``, so the model a fold answers with cannot disagree
    with the type the literal is emitted as.  It reads an explicit kind suffix
    (``1.0_8`` → f2c_r4/f2c_r8 by that width) and otherwise applies the
    BUILD's default width for the literal's class, which is what makes
    ``PRECISION(1.0)`` answer 15 (not 6) in a ``-r8`` session and
    ``DIGITS(1.0d0)`` answer 53 whatever the flags say.

    The DECLARATION is consulted only when no build context was threaded in
    (``flags is None`` — a unit test, ``cpp_ir``'s block-data DATA path), and
    then only for a literal of the SAME CLASS with no surviving kind suffix.
    That is the one case where the declaration is legitimate evidence: the
    literal's width is unspellable without flags, and the declaration's
    storage type is what its class's default resolved to in this unit.  It is
    deliberately NOT a first choice — taking it for a literal that carries a
    kind of its own folded ``real(4) :: y = digits(1.0d0)`` against the
    single-precision model (24 where gfortran answers 53).

    ``None`` when neither authority can name the type — the caller keeps the
    inquiry unfolded rather than answering for the wrong model.
    """
    if flags is not None:
        from src.hir.type_identity import literal_cpp_type
        built = literal_cpp_type(inner, flags.int_width, flags.real_width)
        if built is not None:
            return built
    if not (inner.kind or 0) and _same_type_class(inner, target_cpp_type):
        return target_cpp_type
    return None


def _model_inquiry_value(name: str, expr: HirFunctionCall,
                         target_cpp_type: Optional[Any] = None,
                         flags: Optional[TypeMappingFlags] = None
                         ) -> Optional[Union[int, float]]:
    """The value of a MODEL inquiry call, or None when its model is
    not one this table holds (see ``_MODEL_BY_TYPE``).

    The model is the ARGUMENT's type (``RADIX(0._sp)`` is the single-precision
    model).  The argument's resolved ``cpp_type`` is the authority, but it is
    NOT always available: this fold also runs while a module's exports are
    being built (``module_use_pass``), which is BEFORE expression type
    resolution, so ``0._sp`` arrives with ``cpp_type is None`` and the whole
    enclosing expression — ``ssafmin = real(radix(0._sp),sp)**max(...)`` —
    stopped folding, which is how a cross-file module PARAMETER silently lost
    both its inlined literal and its declaration.

    An argument the fold has no evidence for keeps returning None —
    ``DIGITS`` is 24 for REAL and 31 for INTEGER, so answering the wrong
    model is a silent wrong VALUE, worse than not folding (pinned by
    ``test_model_inquiry_must_not_guess_when_the_type_is_unknown``).  The
    evidence a literal argument carries is read by ``_literal_model_type``
    (the literal's own type, or the declaration's when it is the same class).

    An INTEGER argument's model holds only RADIX/DIGITS/RANGE (see
    ``_integer_model``): EPSILON/TINY/HUGE are defined for REAL and COMPLEX
    arguments only (F2018 16.9.83/198/93), so asking one of an integer
    answers ``None`` rather than inventing a value.
    """
    if not expr.args:
        return None
    first = expr.args[0]
    inner = first.expr if isinstance(first, HirCallArg) else first
    type_name = getattr(getattr(inner, 'cpp_type', None), 'name', '') or ''
    if not type_name and isinstance(inner, HirLiteral):
        type_name = getattr(_literal_model_type(inner, target_cpp_type, flags),
                            'name', '') or ''
    model = _MODEL_BY_TYPE.get(type_name)
    if model is None:
        return None
    return model.get(name)


def _kind_array_inquiry_value(name: str, expr: HirFunctionCall,
                              param_values: Optional[Dict[str, str]],
                              renames: Optional[Mapping[str, str]] = None
                              ) -> Optional[int]:
    """The VALUE of an ISO_FORTRAN_ENV kind-ARRAY reference, or None.

    The two shapes a constant expression states this fact in are the ELEMENT
    (``LOGICAL_KINDS(i)``) and the LENGTH (``SIZE(LOGICAL_KINDS)``) — the two
    halves of F2018 16.10.2 — together with the ``MIN``/``MAX`` an index is
    bounded by (json-fortran's ``logical_kinds(min(3, size(logical_kinds)))``).

    *name* is the FORTRAN name UPPER-CASED, and it selects this question only
    for the family whose value the intrinsic table fixes: a call nothing
    names a kind ARRAY, and ``SIZE``, are answered here; every other call
    answers ``None``.

    The value RULE is not restated here — it is ``hir.const_expr``'s
    (``eval_kind_constant``), the authority the kind-SELECTOR channel already
    folds these forms through, so the same reference cannot yield one kind as
    a selector and another as a value.  It is handed a scope over this
    renderer's own constant table (``_dict_scope``), which is what an index
    naming a named constant resolves through, and the alias map, so a
    USE-renamed spelling folds too.  A form the authority refuses (an index
    it cannot state, one past the array) answers ``None``: the caller keeps
    its loud fallback rather than an element the source never named.

    Asked by BOTH channels of this fold — the VALUE channel (``_call_value``,
    so an enclosing operator can fold through it) and the RENDER channel
    (``_resolve_call``, where the call is the whole initializer) — exactly as
    ``_model_inquiry_value`` is asked by both.  A value that reached only one
    channel would render as a call to a name no translation unit defines.
    """
    from src.intrinsics import intrinsic_module_kind_array
    if name != "SIZE" and intrinsic_module_kind_array(expr.name or "") is None:
        return None
    from src.hir.const_expr import eval_kind_constant
    return eval_kind_constant(expr, _dict_scope(param_values, renames),
                              renames=renames)


def _value_of(expr: Optional[HirExpr],
              param_values: Optional[Dict[str, str]],
              target_cpp_type: Optional[Any] = None,
              renames: Optional[Mapping[str, str]] = None,
              flags: Optional[TypeMappingFlags] = None
              ) -> Optional[Union[int, float]]:
    """The numeric VALUE of a constant expression, or None when unknown.

    This is the FOLD's value channel, and it is deliberately separate from
    rendering: what an expression *renders* to (``f2c::model_radix(0.)``) and
    what it *equals* (``2``) are different questions, and arithmetic can only
    be folded through the second.  ``_resolve_binary`` used to answer the
    second by parsing the first (``int(lv)`` on rendered text), which works
    only while the two coincide — so any operand that rendered as a call made
    every operator above it unresolvable.

    Every result is EXACT: Python's integers are arbitrary-precision and its
    floats are IEEE doubles, so an integer value and a correctly-rounded
    float value are what the C++ literal will hold.  An expression whose
    value is not exactly determined here returns None — never a guess.
    """
    if expr is None:
        return None
    if isinstance(expr, HirLiteral):
        return _literal_value(expr)
    if isinstance(expr, HirVariable):
        val = _param_lookup(param_values, expr.name.lower(), renames)
        if val is None:
            return None
        return _numeral_value(val)
    if isinstance(expr, HirUnaryOp):
        v = _value_of(expr.operand, param_values, target_cpp_type, renames,
                      flags)
        if v is None:
            return None
        return -v if expr.op.strip() == "-" else v
    if isinstance(expr, HirBinaryOp):
        return _binary_value(expr, param_values, target_cpp_type, renames,
                             flags)
    if isinstance(expr, HirFunctionCall):
        return _call_value(expr, param_values, target_cpp_type, renames, flags)
    return None


def _binary_value(expr: HirBinaryOp,
                  param_values: Optional[Dict[str, str]],
                  target_cpp_type: Optional[Any] = None,
                  renames: Optional[Mapping[str, str]] = None,
                  flags: Optional[TypeMappingFlags] = None
                  ) -> Optional[Union[int, float]]:
    """Fold a constant binary operation to its numeric value, or None.

    The operator semantics are Fortran's, not Python's: ``/`` between two
    INTEGERs is integer division (kept as floor division — the behaviour the
    text-based fold this replaces already had, so no existing rendering
    changes), and an INTEGER raised to a negative INTEGER is integer
    arithmetic whose value this fold does not model at all (it returns None
    rather than a float the source never asked for).
    """
    lv = _value_of(expr.left, param_values, target_cpp_type, renames, flags)
    rv = _value_of(expr.right, param_values, target_cpp_type, renames, flags)
    if lv is None or rv is None:
        return None
    op = expr.op.strip()
    both_int = isinstance(lv, int) and isinstance(rv, int)
    if op == "+":
        return lv + rv
    if op == "-":
        return lv - rv
    if op == "*":
        return lv * rv
    if op == "/":
        if rv == 0:
            return None
        return lv // rv if both_int else lv / rv
    if op == "**":
        if both_int and rv < 0:
            return None
        try:
            return lv ** rv
        except (OverflowError, ZeroDivisionError):
            return None
    return None


def _call_value(expr: HirFunctionCall,
                param_values: Optional[Dict[str, str]],
                target_cpp_type: Optional[Any] = None,
                renames: Optional[Mapping[str, str]] = None,
                flags: Optional[TypeMappingFlags] = None
                ) -> Optional[Union[int, float]]:
    """Fold an intrinsic call to its numeric value, or None.

    Only the intrinsics whose value is fully determined by their arguments'
    VALUES are folded: the MODEL inquiries (``_MODEL_BY_TYPE`` — including
    EPSILON/TINY/HUGE, whose result type is the ARGUMENT's, not the
    declaration's), ``_VALUE_OF_FIRST_ARG`` and ``_VALUE_OF_ALL_ARGS``.  Every
    other call — including the square root and the trigonometric family, whose
    correctly-rounded value C++ computes — keeps its existing rendered form.
    """
    name = (expr.name or "").upper()
    if name in _MODEL_INQUIRIES:
        return _model_inquiry_value(name, expr, target_cpp_type, flags)
    # MINVAL / MAXVAL over an array of size ZERO.  F2018 16.9.134 Case (iii)
    # fixes MINVAL's answer at "the positive number of the largest magnitude
    # supported by the processor" and 16.9.128 Case (iii) fixes MAXVAL's at
    # the negative one — the same two values ``HUGE`` and ``-HUGE-1`` name for
    # an integer, which is why the fold reads them from the model table
    # instead of spelling them again.
    #
    # Without this the call stayed unfolded and the DECLARATION it bounded
    # fell to the "deferred extent" placeholder ``"0"``: ``character(0) ::
    # h4(1:minval([(1,i=1,0)],1))`` became a length-0 array, where the
    # standard makes it an array of HUGE(1) elements (each 0 bytes, so the
    # storage is still empty).  gfortran answers exactly the standard's value
    # (measured on 15.2 at both widths).
    if name in ("MINVAL", "MAXVAL"):
        _r = _reduction_over_empty(expr, param_values, renames, flags,
                                   maximum=name == "MAXVAL")
        if _r is not None:
            return _r
    # An ISO_FORTRAN_ENV kind ARRAY's element / length — a VALUE like any
    # other, so an operator above it (``min(3, size(logical_kinds))`` is
    # exactly that) can fold through it.
    _ka = _kind_array_inquiry_value(name, expr, param_values, renames)
    if _ka is not None:
        return _ka
    if name not in _VALUE_OF_FIRST_ARG and name not in _VALUE_OF_ALL_ARGS:
        return None
    if not expr.args:
        return None
    # Only the arguments that carry the value are resolved: MAX/MIN fold
    # over every argument, the conversion family over the first alone (its
    # remainder is a KIND selector — see ``_VALUE_OF_FIRST_ARG``).
    wanted = expr.args if name in _VALUE_OF_ALL_ARGS else expr.args[:1]
    vals: List[Union[int, float]] = []
    for a in wanted:
        inner = a.expr if isinstance(a, HirCallArg) else a
        v = _value_of(inner, param_values, target_cpp_type, renames, flags)
        if v is None:
            return None
        vals.append(v)
    try:
        if name in _VALUE_OF_ALL_ARGS:
            return _VALUE_OF_ALL_ARGS[name](*vals)
        return _VALUE_OF_FIRST_ARG[name](vals[0])
    except (OverflowError, ValueError, TypeError):
        # A non-finite argument (FLOOR(inf) → OverflowError) has no value
        # this fold can state exactly: fall back to the rendered call.
        return None


def resolve_hir_param_expr(expr: Optional[HirExpr], param_values: Optional[Dict[str, str]] = None,
                           target_cpp_type: Optional[Any] = None,
                           struct_types: Optional[Dict[str, list]] = None,
                           renames: Optional[Mapping[str, str]] = None,
                           flags: Optional[TypeMappingFlags] = None,
                           array_shape: Optional[Callable[[str], Optional[list]]] = None,
                           const_exprs: Optional[Mapping[str, HirExpr]] = None,
                           array_lbound: Optional[Callable[[str], Optional[list]]] = None,
                           ) -> Optional[str]:
    """Resolve a HIR constant expression to a C++ literal string.

    Returns ``None`` when *expr* is not a renderable compile-time constant.

    ``array_shape`` answers the DECLARED shape of an array entity by name, as
    a list of extents — the symbol table's ``dimensions``, supplied by the
    caller that holds it.  A constant expression may spell ``SHAPE(a)`` (and
    ``RESHAPE(x, SHAPE(a))``) over an array PARAMETER, including the very
    entity being declared (``a = RESHAPE([...], SHAPE(a))``): the shape is a
    property of the DECLARATION, so it is answered from the declaration and
    never guessed from a rendered value.  Callers without a unit context
    omit it and such an inquiry stays unresolved.

    *flags* is the build's flag set (``-i4``/``-i8``, ``-r4``/``-r8``) — the
    authority for the width of a literal that carries no kind of its own.  A
    MODEL inquiry (``PRECISION(1.0)``) asks about a TYPE, so folding it needs
    to know which type its literal argument has; ``_literal_model_type`` asks
    it from the literal's own kind when one is spelled, and from this build
    otherwise.  Callers that already hold the flags pass them; a caller
    without a build context (a unit test, ``cpp_ir``'s block-data DATA path)
    omits them and the model of an unspelled literal stays unresolved rather
    than guessed.

    ``struct_types`` is the derived-type component authority
    (``src/hir/struct_ctor.struct_type_map``: type → component names and their
    declared defaults).  A structure constructor whose every subexpression is a
    constant IS a constant expression (F2018 10.1.12), so it is a legal
    ``PARAMETER`` value (``TYPE(t), PARAMETER :: P = t(a=1)``) and must fold
    like any other; without the table a constructor call is indistinguishable
    from an unknown function call and the whole named constant loses its value.

    ``renames`` is the REFERRING unit's USE-rename alias map
    (``{local: original}`` — the per-unit half of ``ctx.module_rename_map``),
    dereferenced before every named-constant lookup exactly as
    ``src/hir/const_expr.eval_kind_constant`` does for kind selectors.  An
    alias is never a symbol, so a constant spelled with one has to be
    rewritten to the name the USEd module declares or it resolves nowhere.
    Callers without a unit context omit it (pre-existing behaviour).
    """
    if expr is None:
        return None
    if isinstance(expr, HirLiteral):
        return _resolve_literal(expr, target_cpp_type, param_values, renames)
    if isinstance(expr, HirVariable):
        val = _param_lookup(param_values, expr.name.lower(), renames)
        if val is not None:
            # A named REAL constant in a COMPLEX PARAMETER's initializer
            # needs the same wrapper a real LITERAL does (``chalf = rhalf``),
            # so this is routed through the one helper rather than answering
            # the scalar directly.
            return _as_complex(str(val), target_cpp_type)
        return None
    if isinstance(expr, HirBinaryOp):
        # The SCALAR fold first: it is the overwhelmingly common shape and it
        # is also the discriminator.  An array-valued operand reaches
        # ``_binary_value`` as ``_value_of`` → None (an HirArrayConstructor
        # has no numeric value), so a successful scalar fold PROVES the
        # expression is scalar, and only its failure leaves the
        # array-expression reading to be tried.
        rendered = _resolve_binary(expr, param_values, target_cpp_type, renames,
                                   flags)
        if rendered is not None:
            return rendered
        return _resolve_array_expr(expr, param_values, struct_types, renames,
                                   flags, const_exprs, array_shape,
                                   array_lbound)
    if isinstance(expr, HirUnaryOp):
        rendered = _resolve_unary(expr, param_values, target_cpp_type, renames,
                                  flags)
        if rendered is not None:
            return rendered
        return _resolve_array_expr(expr, param_values, struct_types, renames,
                                   flags, const_exprs, array_shape,
                                   array_lbound)
    if isinstance(expr, HirSubstringRef) and const_exprs is not None:
        # ``base(:)(lo:hi)`` over a constant CHARACTER ARRAY — an element
        # list, one sliced element per selected array element.  A substring
        # of a SCALAR constant is not this shape: its base is not an array
        # expression, so ``_array_element_exprs`` refuses and the answer is
        # None, leaving the caller's declaration-expression fallback.
        elements = _substring_of_constant_array(expr, const_exprs,
                                                param_values, renames)
        if elements is None:
            return None
        if not getattr(expr, 'elem_substr_section', False) \
                and len(elements) == 1:
            # A substring of ONE array element is a scalar CHARACTER
            # (``chr(i)(i:i+1)``): the section's single value IS the value,
            # and a brace list would make it an array value.
            return resolve_hir_param_expr(elements[0], param_values,
                                          struct_types=struct_types,
                                          renames=renames, flags=flags,
                                          const_exprs=const_exprs,
                                          array_shape=array_shape,
                                          array_lbound=array_lbound)
        return _resolve_element_list(elements, param_values, struct_types,
                                     renames, flags, const_exprs)
    if isinstance(expr, HirArrayRef) and const_exprs is not None:
        # A section (or element) of a constant array is an array value (or a
        # scalar one, which the same element list states as a single entry).
        section = _constant_array_section(expr, const_exprs, param_values,
                                          struct_types, renames, flags,
                                          array_shape, array_lbound)
        if section is None:
            return None
        return "{" + ", ".join(section) + "}"
    if isinstance(expr, HirFunctionCall):
        # An ELEMENTAL intrinsic over ARRAY operands is the element-wise
        # application (F2018 16.9), so its value is an element LIST — tried
        # first because ``_resolve_call`` would render one runtime call over
        # the whole array, which is neither a value nor emittable where the
        # constant lives.  A call with no array operand (or a non-elemental
        # one) answers None here and takes the scalar route unchanged.
        element_text = _resolve_elemental_call(
            expr, param_values, target_cpp_type, struct_types, renames,
            flags, const_exprs, array_shape, array_lbound)
        if element_text is not None:
            return element_text
        return _resolve_call(expr, param_values, target_cpp_type, struct_types,
                             renames, flags, array_shape, array_lbound)
    if isinstance(expr, HirArrayConstructor):
        return _resolve_array_constructor(expr, param_values, struct_types,
                                          renames, flags, const_exprs,
                                          array_shape, array_lbound)
    if isinstance(expr, HirMemberAccess):
        return _resolve_member_access(expr, param_values, target_cpp_type,
                                      struct_types, renames, flags)
    return None


def seed_param_values_from_imports(param_values: Dict[str, str],
                                   external_module_use: Optional[Dict[Tuple[str, str], Dict[str, Dict]]],
                                   file_id: str,
                                   unit_name: str,
                                   flags: Optional[TypeMappingFlags] = None
                                   ) -> None:
    """Fold USE-imported module PARAMETERs into *param_values* (in place).

    Reads the ModuleUsePass authority (``external_module_use``, keyed by
    ``(file_id, unit)``) and records each imported PARAMETER's rendered
    literal under BOTH its local (possibly renamed) and original spellings.
    This is the single seeding every PARAMETER consumer performs before
    folding its own expressions — ParamCollectPass (for PARAMETER
    declarations) and the module-variable-initializer fold in
    LowerToCppIRPass — so the consumers can never diverge on what an
    imported constant renders to.

    A PARAMETER ARRAY is skipped: its ``{...}`` initializer is not a scalar
    constant, and folding a whole-array reference to that string would
    corrupt a scalar table entry.  Converted-module imports may carry the
    HIR init expression while external-module imports carry the
    already-rendered literal; both are accepted, the former rendered
    against the table content accumulated so far.
    """
    from src.cpp_ir.cpp_types import CppArrayType
    ext_use = (external_module_use or {}).get((file_id, unit_name), {})
    for local, info in ext_use.items():
        if info is None or not info.get("is_parameter"):
            continue
        if isinstance(info.get("cpp_type"), CppArrayType):
            continue
        init: Optional[Union[str, HirExpr]] = info.get("init_value")
        if init is None:
            continue
        rendered: Optional[str] = init if isinstance(init, str) \
            else resolve_hir_param_expr(init, param_values, flags=flags)
        if rendered:
            param_values.setdefault(local.lower(), rendered)
            orig = (info.get("name") or local).lower()
            param_values.setdefault(orig, rendered)


def _select_constant_elements(indices: List[Any],
                              base_elements: List[HirExpr],
                              param_values: Optional[Dict[str, str]] = None,
                              renames: Optional[Mapping[str, str]] = None,
                              ) -> Optional[List[HirExpr]]:
    """The elements of a constant array a subscript list selects, or ``None``.

    A subscript entry is either a scalar (one element) or a ``[lo, hi]``
    pair (an array section, whose omitted bounds are ``None``).  The result
    is the run of element EXPRESSIONS in array-element order, so every
    consumer — a CHARACTER substring section that slices each element, or an
    array-valued constant that just needs the values — reads one selection
    rule.

    ``None`` for a bound this fold cannot state as a constant INTEGER, or one
    outside the declared extent (including a reversed range: a zero-size
    section has no bound pair the element list could keep).
    """
    selected: List[HirExpr] = list(base_elements)
    for idx in indices:
        if isinstance(idx, (list, tuple)):
            lo, hi, st = _triplet(idx)
            lo_i = 1 if lo is None else _int_constant(lo, param_values,
                                                      renames)
            hi_i = len(selected) if hi is None else _int_constant(hi,
                                                                  param_values,
                                                                  renames)
            st_i = 1 if st is None else _int_constant(st, param_values,
                                                      renames)
            if lo_i is None or hi_i is None or st_i is None or st_i == 0:
                return None
            if st_i > 0:
                if lo_i < 1 or hi_i > len(selected) or hi_i < lo_i:
                    return None
                selected = selected[lo_i - 1:hi_i:st_i]
            else:
                if lo_i < 1 or lo_i > len(selected) or hi_i < 1:
                    return None
                selected = selected[lo_i - 1:hi_i - 2 if hi_i > 1 else None:
                                    st_i]
        else:
            if idx is None:
                return None
            k = _int_constant(idx, param_values, renames)
            if k is None or k < 1 or k > len(selected):
                return None
            selected = [selected[k - 1]]
    return selected


def _substring_of_constant_array(expr: HirExpr,
                                 const_exprs: Optional[Mapping[str, HirExpr]],
                                 param_values: Optional[Dict[str, str]],
                                 renames: Optional[Mapping[str, str]] = None,
                                 ) -> Optional[List[HirExpr]]:
    """Elements of ``base(:)(lo:hi)`` over a constant CHARACTER array.

    ``character(*), parameter :: s0(*) = [...]`` / ``expect(*) = s0(:)(2:3)``
    — the section selects elements of a named constant and the substring
    applies to EACH of them (F2018 9.4.2: a substring of an array element).
    The base's elements come from its DECLARATION (``const_exprs``, the
    declaring unit's own PARAMETER initializers — a named constant's
    declaration IS its value, F2018 19.3.1), and each element is sliced
    through the CHARACTER channel, so the value and its length are stated by
    the same authority that reads any other constant CHARACTER expression.

    ``None`` — never a guess — for a base that is not a constant array, a
    non-constant substring bound, a bound outside the value's length, or an
    element that is not a constant CHARACTER.
    """
    # The base is the sliced NAME itself (``HirSubstringRef.name``); a
    # member chain (``o%a(:)(2:3)``) carries it on ``target`` instead, and a
    # whole array has no subscript list at all.
    target = getattr(expr, 'target', None)
    base_name = (getattr(target, 'name', '') or
                 getattr(expr, 'name', '') or "").lower()
    base = (const_exprs or {}).get(base_name)
    if not base_name or base is None:
        return None
    base_elements = _array_element_exprs(base, const_exprs, param_values,
                                         renames)
    if base_elements is None:
        return None
    # Select the section's elements.  A subscript may be a scalar (one
    # element) or a [lo, hi] pair (a range); an unbounded bound is the
    # array's own end, which the element list already delimits.  An empty
    # list is the whole array (``s0(:)`` in the HIR is the name with no
    # subscripts).
    indices = getattr(target, 'indices', None) or \
        getattr(expr, 'indices', None) or []
    selected = _select_constant_elements(indices, base_elements,
                                         param_values, renames)
    if selected is None:
        return None
    lo = _int_constant(getattr(expr, 'start', None), param_values, renames)
    hi = _int_constant(getattr(expr, 'end', None), param_values, renames)
    if getattr(expr, 'start', None) is None \
            and getattr(expr, 'end', None) is None:
        # NO substring part is written: ``a(:)`` reaches the HIR as the base
        # name with a section list and no bounds, so the reference denotes the
        # section's ELEMENTS as they are — not a CHARACTER slice of each.
        # (A CHARACTER base takes the same answer; slicing an absent bound is
        # the whole element, which is the element itself.)
        return selected
    if not selected and (lo is None or hi is None):
        return None
    out: List[HirExpr] = []
    for elem in selected:
        value = _const_char_value(elem, param_values, renames)
        if value is None:
            return None
        vlen = len(value)
        e_lo = 1 if lo is None else lo
        e_hi = vlen if hi is None else hi
        if e_lo < 1 or e_hi > vlen or e_hi < e_lo:
            return None
        text = value[e_lo - 1:e_hi]
        q = "'"
        out.append(HirLiteral(value=q + text.replace(q, q * 2) + q,
                              lit_type="CHARACTER"))
    return out


def _implied_do_is_empty(e: HirImpliedDo,
                         param_values: Optional[Dict[str, str]],
                         renames: Optional[Mapping[str, str]]) -> bool:
    """Whether an implied-DO's trip count is a compile-time ZERO.

    F2018 9.5.2.4: the body is executed once per value of the do-variable in
    ``start, start+step, ...`` up to ``end``.  An empty range therefore
    contributes nothing, which is what makes ``[(1,i=1,0)]`` a zero-length
    array rather than an unreadable expression.

    Only a count that folds to exactly zero answers True.  Anything else —
    a non-constant bound, a negative count (zero iterations too, but reaching
    that answer needs the same fold), an unknown step — is False, so the
    caller keeps its historical ``None`` refusal rather than guessing.
    """
    def _int_of(x: Optional[HirExpr]) -> Optional[int]:
        v = _value_of(x, param_values, None, renames)
        return int(v) if isinstance(v, (int, float)) else None

    start = _int_of(e.start)
    end = _int_of(e.end)
    if start is None or end is None:
        return False
    step = _int_of(e.step) if e.step is not None else 1
    if step is None:
        return False
    if step == 0:
        return False
    if step > 0:
        return start > end
    return start < end


def _element_type_name_of_constructor(arr: Any,
                                      flags: Optional[TypeMappingFlags],
                                      ) -> str:
    """The C++ type name of a constructor's ELEMENTS, or ``""``.

    The elements of a constant array constructor share one type (F2018
    R770 C7110 requires the ac-values to agree when no type-spec is given),
    so the first element that carries a declared type answers for the array.
    ``flags`` is the build's mapping, so ``-i8`` moves a default INTEGER to
    ``f2c_i8`` exactly as the declaration would.
    """
    from src.ast_nodes import ScalarType
    from src.type_mapping import fortran_to_cpp_type, TypeMappingFlags
    # An implied-DO states the type on its BODY (the ac-value it repeats), so
    # a constructor whose only ac-value is an implied-DO — which is exactly
    # the ``[(1,i=1,0)]`` shape — carries it there and nowhere else.
    def _first_literal(node: Any, depth: int = 0) -> Any:
        if node is None or depth > 8:
            return None
        if isinstance(node, HirImpliedDo):
            for b in (getattr(node, 'body', None) or []):
                hit = _first_literal(b, depth + 1)
                if hit is not None:
                    return hit
            return None
        return node

    elems = getattr(arr, 'elements', None) or []
    for e in elems:
        e = _first_literal(e)
        if e is None:
            continue
        lt = (getattr(e, 'lit_type', '') or '').upper()
        if not lt:
            continue
        try:
            mapped = fortran_to_cpp_type(ScalarType(base=lt, kind=0),
                                         flags or TypeMappingFlags())
        except Exception:
            return ""
        return getattr(mapped, 'name', '') or ''
    return ""


def _reduction_over_empty(expr: HirFunctionCall,
                          param_values: Optional[Dict[str, str]],
                          renames: Optional[Mapping[str, str]],
                          flags: Optional[TypeMappingFlags],
                          maximum: bool) -> Optional[Union[int, float]]:
    """``MINVAL``/``MAXVAL`` over an array of size zero, or None.

    F2018 16.9.134 Case (iii) (MINVAL) and 16.9.128 Case (iii) (MAXVAL) state
    the answer for a zero-size ARRAY:

    * MINVAL — *"the positive number of the largest magnitude supported by the
      processor for numbers of the type and kind"*;
    * MAXVAL — the negative counterpart.

    Integer and REAL are the types those clauses name, and the model table
    already holds both values for them, so they are read from there rather
    than restated (``HUGE`` for MINVAL, ``-HUGE-1`` for MAXVAL, which is the
    lowest INTEGER rather than ``-HUGE``).

    Only a SIZE that is provably zero answers.  A non-empty array, or one
    whose elements this fold cannot enumerate, returns None and keeps whatever
    the caller did before.
    """
    if not expr.args:
        return None
    first = expr.args[0]
    arr = first.expr if isinstance(first, HirCallArg) else first
    elements = _array_element_exprs(arr, None, param_values, renames,
                                   None, None, None, flags)
    if elements is None or elements:
        return None          # unknown size, or a non-empty array
    # The result's type is the ELEMENT's (F2018 16.9.134 Result
    # Characteristics).  Only INTEGER and REAL are answered: CHARACTER's rule
    # is a character STRING with every character CHAR(n-1), which is a value
    # this numeric channel cannot carry, and LOGICAL has no minimum at all.
    # The ELEMENT's type.  ``cpp_type`` is not resolved yet at every point
    # this fold runs (module exports are folded before expression type
    # resolution), so the element LITERAL's own declared type is the fallback
    # — the same evidence ``_literal_model_type`` reads for a MODEL inquiry.
    _et = getattr(arr, 'cpp_type', None)
    _tname = getattr(_et, 'name', '') or ''
    if not _tname:
        _tname = _element_type_name_of_constructor(arr, flags)
    model = _MODEL_BY_TYPE.get(_tname)
    if model is None or 'HUGE' not in model:
        return None
    if not (_tname.startswith('f2c_i') or _tname.startswith('f2c_r')):
        return None
    huge = model['HUGE']
    return (-huge - 1) if maximum else huge


def _array_element_exprs(expr: Optional[HirExpr],
                         const_exprs: Optional[Mapping[str, HirExpr]] = None,
                         param_values: Optional[Dict[str, str]] = None,
                         renames: Optional[Mapping[str, str]] = None,
                         array_shape: Optional[Callable[[str], Optional[list]]] = None,
                         array_lbound: Optional[Callable[[str], Optional[list]]] = None,
                         struct_types: Optional[Dict[str, list]] = None,
                         flags: Optional[TypeMappingFlags] = None,
                         ) -> Optional[List[HirExpr]]:
    """The constant ELEMENT expressions an ARRAY-valued expression denotes.

    A PARAMETER array's declaration IS its value (F2018 19.3.1), and that
    value may be written as an array EXPRESSION, not only as a bare
    constructor: ``real, parameter :: x(3) = 2.0 * [real :: 1, 2, 3]``
    (gfortran PR69514).  C++ has no elementwise operator to give a static
    initializer, so the declaration's initializer has to be the element LIST
    — which means asking this one question ("which element expressions does
    this expression denote?") and pushing the operator onto each element,
    with the scalar broadcast of F2018 10.1.4 for a scalar operand.

    The expression is asked for its elements only AFTER the scalar fold has
    refused it (``_resolve_array_expr``): the walk below visits the whole
    operand tree, so doing it first would tax every scalar constant
    expression in the project.

    The answer is HIR EXPRESSIONS, not rendered text, so each element is then
    folded and rendered by exactly the channel a scalar constant uses.  A
    text-level join cannot do this job: ``2 ** 3`` has no C++ operator, and
    ``/`` between INTEGERs must stay integer division — both are the VALUE
    channel's rules, and applying them per element is what keeps an array
    constant's elements identical to the same expression written scalar.
    Rendering per element (rather than here) also keeps ``target_cpp_type``
    and the renames/struct tables flowing the way every other element does.

    ``None`` — never a guess — for anything whose element count or element
    values this fold cannot state:

    * an ac-implied-do, whose VALUES come from a per-iteration binding of its
      do-variable that an element EXPRESSION cannot carry
      (``_implied_do_elements`` is the one authority that expands one);
    * two array operands of different shape (not conformable, so not a
      constant this fold may state).

    ``//`` is an ORDINARY element-wise operator here when an operand is an
    array (F2018 10.1.5.3: an array concatenated with a scalar appends the
    scalar to every element, and two arrays combine elementwise).  The
    scalar CHARACTER channel (``_const_char_literal``) owns the all-scalar
    reading, which the caller has already tried and this function is only
    reached after it refused; the per-element ``//`` nodes it produces are
    folded back through that same channel.
    """
    if isinstance(expr, HirArrayConstructor):
        elements: List[HirExpr] = []
        for e in expr.elements:
            if e is None:
                return None
            if isinstance(e, HirImpliedDo):
                # An implied-DO whose trip count is a compile-time ZERO
                # contributes NO elements (F2018 9.5.2.4: the loop body is
                # executed for each value of the do-variable in the range,
                # and an empty range executes it zero times).  Answering
                # ``None`` for every implied-DO made a constructor that is
                # provably EMPTY indistinguishable from one this fold cannot
                # read — and the empty case is exactly what a reduction over
                # it needs (``minval([(1,i=1,0)],1)``).
                if _implied_do_is_empty(e, param_values, renames):
                    continue
                return None
            elements.append(e)
        return elements
    if isinstance(expr, HirArrayRef) and const_exprs is not None:
        # A section (or element) of a constant array — ``x(1:2, 2)``.  The
        # section's run is folded for its VALUES, so the element run is taken
        # from the base's rendered declaration and each value becomes the
        # literal it is (see ``_value_text_literal``); the subscripts are
        # resolved against the DECLARED extent and lower bound of each
        # dimension, not against the flat run.
        return _constant_array_value_literals(expr, const_exprs, param_values,
                                              renames, array_shape,
                                              array_lbound)
    if isinstance(expr, HirVariable) and const_exprs is not None:
        # A WHOLE constant array named as an operand — ``MERGE(array, -array,
        # mask)``.  A named constant's declaration IS its value (F2018
        # 19.3.1), so its element expressions are that declaration's values
        # in array-element order.  Without this arm the name contributed
        # nothing, the enclosing elemental call could not be applied element
        # by element, and the whole call was emitted as one brace-list entry
        # — which is not an expression, so nothing compiled
        # (gap_dg_merge_init_expr's ``array_6 = MERGE(array, -array, mask)``).
        # A SCALAR constant answers None here: its rendered value is not a
        # brace list, so the caller's scalar-broadcast path takes it.
        base = (const_exprs or {}).get((expr.name or "").lower())
        if base is None:
            return None
        values = _constant_array_values(base, const_exprs, param_values,
                                        struct_types, renames, flags,
                                        array_shape, array_lbound)
        if values is None:
            return None
        out: List[HirExpr] = []
        for v in values:
            lit = _value_text_literal(v)
            if lit is None:
                return None
            out.append(lit)
        return out
    if isinstance(expr, HirBinaryOp):
        op = (expr.op or "").strip()
        left = _array_element_exprs(expr.left, const_exprs, param_values,
                                    renames, array_shape, array_lbound,
                                    struct_types, flags)
        right = _array_element_exprs(expr.right, const_exprs, param_values,
                                     renames, array_shape, array_lbound,
                                     struct_types, flags)
        if left is not None and right is not None:
            if len(left) != len(right):
                return None
            return [HirBinaryOp(op=op, left=a, right=b)
                    for a, b in zip(left, right)]
        if left is not None:
            return [HirBinaryOp(op=op, left=a, right=expr.right) for a in left]
        if right is not None:
            return [HirBinaryOp(op=op, left=expr.left, right=b) for b in right]
        return None
    if isinstance(expr, HirUnaryOp):
        inner = _array_element_exprs(expr.operand, const_exprs, param_values,
                                     renames, array_shape, array_lbound,
                                     struct_types, flags)
        if inner is None:
            return None
        return [HirUnaryOp(op=expr.op, operand=a) for a in inner]
    if isinstance(expr, HirSubstringRef) and const_exprs is not None:
        # ``base(:)(lo:hi)`` — a substring of every element the section
        # selects (see _substring_of_constant_array).
        return _substring_of_constant_array(expr, const_exprs, param_values,
                                            renames)
    return None


def _constant_array_section(expr: HirArrayRef,
                            const_exprs: Optional[Mapping[str, HirExpr]],
                            param_values: Optional[Dict[str, str]] = None,
                            struct_types: Optional[Dict[str, list]] = None,
                            renames: Optional[Mapping[str, str]] = None,
                            flags: Optional[TypeMappingFlags] = None,
                            array_shape: Optional[Callable[[str], Optional[list]]] = None,
                            array_lbound: Optional[Callable[[str], Optional[list]]] = None,
                            ) -> Optional[List[str]]:
    """The rendered elements a reference to a constant array denotes."""
    base = (const_exprs or {}).get((expr.name or "").lower())
    if base is None:
        return None
    values = _constant_array_values(base, const_exprs, param_values,
                                    struct_types, renames, flags,
                                    array_shape, array_lbound)
    if values is None:
        return None
    shape = array_shape(expr.name.lower()) if array_shape else None
    if shape is None:
        return None
    offsets = _section_offsets(expr.indices or [], shape,
                               lower_bounds=array_lbound(expr.name.lower())
                               if array_lbound else None,
                               param_values=param_values, renames=renames)
    if offsets is None:
        return None
    try:
        return [values[o] for o in offsets]
    except IndexError:
        return None


def _constant_array_value_literals(expr: HirArrayRef,
                                  const_exprs: Optional[Mapping[str, HirExpr]],
                                  param_values: Optional[Dict[str, str]],
                                  renames: Optional[Mapping[str, str]],
                                  array_shape: Optional[Callable[[str], Optional[list]]],
                                  array_lbound: Optional[Callable[[str], Optional[list]]],
                                  ) -> Optional[List[HirExpr]]:
    """The section's element values, as the HIR literals they are.

    A section of a constant array is a run of constants already decided by
    the declaration; expressing each as the literal it denotes lets the
    ordinary element-wise channels (a ``+1`` on the section, a substring of
    it) fold through the same code as a written literal, instead of a
    separate text path that could disagree with it.
    """
    base = (const_exprs or {}).get((expr.name or "").lower())
    if base is None:
        return None
    values = _constant_array_values(base, const_exprs, param_values, None,
                                    renames, None, array_shape, array_lbound)
    shape = array_shape(expr.name.lower()) if array_shape else None
    if values is None or shape is None:
        return None
    offsets = _section_offsets(expr.indices or [], shape,
                               lower_bounds=array_lbound(expr.name.lower())
                               if array_lbound else None,
                               param_values=param_values, renames=renames)
    if offsets is None:
        return None
    out: List[HirExpr] = []
    for o in offsets:
        if o < 0 or o >= len(values):
            return None
        lit = _value_text_literal(values[o])
        if lit is None:
            return None
        out.append(lit)
    return out


def _value_text_literal(text: str) -> Optional[HirExpr]:
    """The HIR literal a rendered constant VALUE denotes, or ``None``.

    Numeric and quoted CHARACTER spellings are recognized; anything else —
    a runtime call, a composite — is refused rather than carried as raw text,
    because an element must keep participating in the constant fold (an
    operator applied to it is folded by its VALUE, not by its spelling).
    """
    t = (text or "").strip()
    if not t:
        return None
    if len(t) >= 2 and t[0] == t[-1] and t[0] in "'\"":
        return HirLiteral(value=t[1:-1].replace(t[0] * 2, t[0]),
                          lit_type="CHARACTER")
    if _INT_TEXT_RE.match(t):
        return HirLiteral(value=int(t), lit_type="INTEGER")
    if _REAL_TEXT_RE.match(t):
        return HirLiteral(value=float(t.rstrip("LlDd")), lit_type="REAL")
    return None


def _constant_array_values(base: HirExpr,
                           const_exprs: Optional[Mapping[str, HirExpr]],
                           param_values: Optional[Dict[str, str]],
                           struct_types: Optional[Dict[str, list]],
                           renames: Optional[Mapping[str, str]],
                           flags: Optional[TypeMappingFlags],
                           array_shape: Optional[Callable[[str], Optional[list]]] = None,
                           array_lbound: Optional[Callable[[str], Optional[list]]] = None,
                           ) -> Optional[List[str]]:
    """The rendered ELEMENT VALUES of a constant array's declaration, flat.

    A named constant array's declaration is a value expression, and this fold
    renders it as the C++ initializer list it will be emitted as.  Two
    spellings reach here: a bare constructor (whose values are its elements,
    each rendered by the scalar channel) and any other array-VALUED
    expression — ``RESHAPE(...)``, an element-wise operation — which produces
    a complete brace list whose top-level entries ARE the element values, so
    the list is split at its own top-level commas rather than re-derived.
    """
    if isinstance(base, HirArrayConstructor):
        text = _resolve_array_constructor(base, param_values, struct_types,
                                          renames, flags, const_exprs,
                                          array_shape, array_lbound)
    else:
        text = resolve_hir_param_expr(base, param_values,
                                      struct_types=struct_types,
                                      renames=renames, flags=flags,
                                      const_exprs=const_exprs,
                                      array_shape=array_shape,
                                      array_lbound=array_lbound)
    if not text or not text.startswith("{") or not text.endswith("}"):
        return None
    return _split_top_level(text[1:-1])


def _split_top_level(body: str) -> Optional[List[str]]:
    """Split an initializer list's body at its TOP-LEVEL commas.

    Parentheses, braces and brackets are tracked, so an element that is
    itself a call or a nested list stays one entry.
    """
    out: List[str] = []
    depth = 0
    cur: List[str] = []
    for ch in body:
        if ch in "({[":
            depth += 1
        elif ch in ")}]":
            depth -= 1
        if ch == ',' and depth == 0:
            out.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    tail = "".join(cur).strip()
    if tail:
        out.append(tail)
    elif out:
        return None
    return out


def _triplet(idx: Any) -> Tuple[Any, Any, Any]:
    """``(lo, hi, step)`` of a subscript triplet, with omitted ends as None.

    A range subscript is a ``[lo, hi]`` pair or a ``[lo, hi, step]`` triple
    (the parser's spelling for ``a(3:1:-1)``); an entry it could not convert
    is ``None``, which the caller refuses.
    """
    if not isinstance(idx, (list, tuple)):
        return (None, None, None)
    lo = idx[0] if len(idx) > 0 else None
    hi = idx[1] if len(idx) > 1 else None
    st = idx[2] if len(idx) > 2 else None
    return (lo, hi, st)


def _section_offsets(indices: List[Any], shape: List[int],
                     lower_bounds: Optional[List[int]] = None,
                     param_values: Optional[Dict[str, str]] = None,
                     renames: Optional[Mapping[str, str]] = None,
                     ) -> Optional[List[int]]:
    """Flat element offsets a section of a declared-shape array selects.

    Each subscript is a scalar (one index) or a ``[lo, hi]`` pair (a range
    whose omitted bounds are the dimension's own — F2018 9.5.3.2: an omitted
    lower bound is that dimension's lower bound, an omitted upper bound its
    upper bound).  The result is in array-element order: the FIRST subscript
    varies fastest, which is the order a Fortran array's element list is
    stored in.

    ``None`` — never a guess — for a non-constant or out-of-range subscript.
    """
    per_dim: List[List[int]] = []
    rank = len(shape)
    for k in range(rank):
        # An ELIDED subscript (``a(:, 2)``) selects the whole dimension.  The
        # parser spells it as ``None`` inside the index list — or by leaving
        # the list SHORT — and either way F2018 9.5.3.2 gives it the
        # dimension's own bounds, exactly like ``:``.  Treating it as
        # unfoldable dropped the constant ``d = reshape(c(3:2:-1,:), ...)``
        # (measured: gap_dg_array_initializer_2).
        idx = indices[k] if k < len(indices) else None
        # The declared dimension's bounds.  A lower bound is 1 unless the
        # declaration states otherwise (F2018 8.5.8.2).
        lb = 1
        if isinstance(lower_bounds, (list, tuple)) \
                and k < len(lower_bounds) \
                and isinstance(lower_bounds[k], int):
            lb = lower_bounds[k]
        ub = lb + shape[k] - 1
        if isinstance(idx, (list, tuple)):
            lo, hi, st = _triplet(idx)
            lo_i = lb if lo is None else _int_constant(lo, param_values,
                                                       renames)
            hi_i = ub if hi is None else _int_constant(hi, param_values,
                                                       renames)
            st_i = 1 if st is None else _int_constant(st, param_values,
                                                      renames)
            if lo_i is None or hi_i is None or st_i is None or st_i == 0:
                return None
            # A triplet selects the elements the stride reaches; its direction
            # is the stride's (F2018 9.5.3.2), so a descending 1:4:-1 run is
            # expressed by the LAST element being below the first.  Bounds are
            # the physical subscripts; the offsets are taken from the declared
            # lower bound.
            if st_i > 0:
                if lo_i < lb or hi_i > ub or hi_i < lo_i:
                    return None
                run = range(lo_i - lb, hi_i - lb + 1, st_i)
            else:
                if lo_i < lb or lo_i > ub or hi_i < lb:
                    return None
                run = range(lo_i - lb, hi_i - lb - 1, st_i)
            per_dim.append(list(run))
        else:
            if idx is None:
                per_dim.append(list(range(0, shape[k])))
                continue
            i_i = _int_constant(idx, param_values, renames)
            if i_i is None or i_i < lb or i_i > ub:
                return None
            per_dim.append([i_i - lb])
    # One subscript per dimension: an elided trailing subscript was filled
    # above, and an index list longer than the rank is malformed.
    if len(per_dim) != rank:
        return None
    strides: List[int] = []
    acc = 1
    for k in range(rank):
        strides.append(acc)
        acc *= shape[k]
    offsets: List[int] = []
    # Array-element order: the last subscript advances slowest.
    def walk(k: int, base: int) -> None:
        if k == rank:
            offsets.append(base)
            return
        for i in per_dim[k]:
            walk(k + 1, base + i * strides[k])
    walk(0, 0)
    return offsets


def _resolve_array_expr(expr: HirExpr,
                        param_values: Optional[Dict[str, str]],
                        struct_types: Optional[Dict[str, list]] = None,
                        renames: Optional[Mapping[str, str]] = None,
                        flags: Optional[TypeMappingFlags] = None,
                        const_exprs: Optional[Mapping[str, HirExpr]] = None,
                        array_shape: Optional[Callable[[str], Optional[list]]] = None,
                        array_lbound: Optional[Callable[[str], Optional[list]]] = None,
                        ) -> Optional[str]:
    """The element list of an ARRAY-valued binary/unary expression, or None.

    ``None`` when the expression is not array-valued, which is the caller's
    signal that its operand really has no constant value to state.  This is
    the reading ``resolve_hir_param_expr`` falls back to after the scalar fold
    has refused; it is not tried first because the tree walk it needs is paid
    on every scalar expression too (measured: 26% of a 31-node fold).
    """
    elements = _array_element_exprs(expr, const_exprs, param_values, renames,
                                    array_shape, array_lbound,
                                    struct_types, flags)
    if elements is None:
        return None
    return _resolve_element_list(elements, param_values, struct_types, renames,
                                 flags, const_exprs, array_shape, array_lbound)


def _resolve_element_list(elements: List[HirExpr],
                          param_values: Optional[Dict[str, str]],
                          struct_types: Optional[Dict[str, list]] = None,
                          renames: Optional[Mapping[str, str]] = None,
                          flags: Optional[TypeMappingFlags] = None,
                          const_exprs: Optional[Mapping[str, HirExpr]] = None,
                          array_shape: Optional[Callable[[str], Optional[list]]] = None,
                          array_lbound: Optional[Callable[[str], Optional[list]]] = None,
                          ) -> Optional[str]:
    """Render one element per expression, as a C++ initializer list.

    THE renderer of an array-valued constant's element list — both spellings
    of such a constant go through it: a bare constructor (whose elements are
    its ``elements``) and an array EXPRESSION (whose elements
    ``_array_element_exprs`` derived), so the two cannot disagree about what
    an element renders to.
    """
    parts: List[str] = []
    for elem in elements:
        s = resolve_hir_param_expr(elem, param_values,
                                   struct_types=struct_types, renames=renames,
                                   flags=flags, const_exprs=const_exprs,
                                   array_shape=array_shape,
                                   array_lbound=array_lbound)
        if s is None:
            return None
        parts.append(s)
    return "{" + ", ".join(parts) + "}"


def _elem_is_array_valued(expr: Optional[HirExpr],
                          array_shape: Optional[Callable[[str], Optional[list]]] = None,
                          const_exprs: Optional[Mapping[str, HirExpr]] = None,
                          ) -> bool:
    """Whether an ac-value denotes an ARRAY (so it contributes many values).

    The shape of the VALUE, asked of the expression itself: a section (any
    range subscript), a whole array name, an array constructor, or an
    operator over one of those.  A scalar subscript list denotes ONE element
    and stays a scalar value.
    """
    if expr is None:
        return False
    if isinstance(expr, HirArrayConstructor):
        return True
    if isinstance(expr, HirArrayRef):
        return any(isinstance(i, (list, tuple)) for i in (expr.indices or []))
    if isinstance(expr, HirSubstringRef):
        # The R918 flag is the type layer's own answer to "is this section an
        # ARRAY of substring-designated elements?" — the same authority the
        # lowering reads, so the two cannot disagree.  A reference that
        # writes NO substring bounds is a plain array section (``a(:)``), and
        # that IS array-valued whatever its element type.
        if getattr(expr, 'start', None) is None \
                and getattr(expr, 'end', None) is None:
            return True
        return bool(getattr(expr, 'elem_substr_section', False))
    if isinstance(expr, HirBinaryOp):
        return (_elem_is_array_valued(expr.left, array_shape, const_exprs)
                or _elem_is_array_valued(expr.right, array_shape, const_exprs))
    if isinstance(expr, HirUnaryOp):
        return _elem_is_array_valued(expr.operand, array_shape, const_exprs)
    if isinstance(expr, HirFunctionCall):
        # An ELEMENTAL intrinsic applied to an array operand IS array-valued
        # (F2018 16.9 — the result has the array's shape).  The name is asked
        # of the constant fold's own elemental set, so a name the fold cannot
        # apply element by element is never reported as an array here either.
        from src.intrinsics import (
            CONSTANT_ELEMENTAL_INTRINSICS as _CEI)
        if (expr.name or "").upper() not in _CEI:
            return False
        return any(_elem_is_array_valued(
                       a.expr if isinstance(a, HirCallArg) else a,
                       array_shape, const_exprs)
                   for a in (expr.args or []))
    if isinstance(expr, HirVariable):
        # A named constant is an array exactly when its DECLARATION is one —
        # the typed HIR's own answer for the reference, else the declared
        # shape.  Being present in the constant table proves nothing:
        # ``character(*), parameter :: a = 'ice'`` is a table entry like any
        # other, and treating it as an array value dropped the whole
        # constructor (measured: gap_dg_assumed_charlen_parameter's ``c``).
        from src.cpp_ir.cpp_types import CppArrayType as _CATv
        if isinstance(getattr(expr, 'cpp_type', None), _CATv):
            return True
        return bool(array_shape and array_shape(expr.name.lower()) is not None)
    return False


def _drop_kind_selector(name: str, arg_nodes: List[Any],
                        keyword_args: Any = None) -> List[Any]:
    """*arg_nodes* without the trailing KIND selector an intrinsic may take.

    The statement path drops that selector through
    ``intrinsics.KIND_SELECTOR_VALUE_ARITY`` — the runtime helper's result
    already carries the selector's width.  The CONSTANT path had no such rule
    and rendered the selector as an extra operand:
    ``f2c::len_trim<f2c_i4>("aa", 4)`` against a one-operand helper, which is
    the CPP_BUILD_FAIL behind gap_dg_len_trim.

    F2018 16.9.113 (LEN_TRIM) and the rest of the table make KIND an optional
    SELECTOR whose value fixes only the RESULT's kind — the very fact the
    ``{w}`` substitution already reads from the declaration.  Passing it on
    states the width twice and in a form no helper declares.

    Keyed on the ARITY the standard's argument lists state, never on the
    argument's spelling, so a positional and a ``KIND=`` selector are one
    fact.  CMPLX is excluded: its own block already dropped and recorded its
    selector, and truncating again would discard the width it resolved.

    A ``KIND=`` KEYWORD needs its own reading.  Arity alone truncates a
    TRAILING selector, which is where the positional form always sits — but a
    keyword call may omit value operands before it:
    ``index(s, 'b', kind=8)`` has THREE value operands, so nothing is
    trailing and the selector survived as an operand
    (``f2c::index<f2c_i8>(s, "b", 8)``).  The statement path never sees that
    shape because it pads omitted optionals with ``nullptr`` slots; the
    constant fold has no padding, so it drops the actual the node itself
    recorded.  Both spellings therefore land on one rule.
    """
    from src.intrinsics import KIND_SELECTOR_VALUE_ARITY as _KSVA
    up = (name or "").upper()
    if up == "CMPLX":
        return arg_nodes
    # The KEYWORD form: the node recorded WHICH actual is the selector.
    for _kw, _idx in (keyword_args or ()):
        if str(_kw).lower() == "kind":
            return [a for _i, a in enumerate(arg_nodes) if _i != _idx]
    arity = _KSVA.get(up)
    if arity is None:
        return arg_nodes
    return arg_nodes[:arity] if len(arg_nodes) > arity else arg_nodes


def _resolve_elemental_call(expr: HirFunctionCall,
                            param_values: Optional[Dict[str, str]] = None,
                            target_cpp_type: Optional[Any] = None,
                            struct_types: Optional[Dict[str, list]] = None,
                            renames: Optional[Mapping[str, str]] = None,
                            flags: Optional[TypeMappingFlags] = None,
                            const_exprs: Optional[Mapping[str, HirExpr]] = None,
                            array_shape: Optional[Callable[[str], Optional[list]]] = None,
                            array_lbound: Optional[Callable[[str], Optional[list]]] = None,
                            ) -> Optional[str]:
    """The element list of an ELEMENTAL intrinsic applied to array operands.

    F2018 16.9: an elemental intrinsic's array argument makes the result the
    element-wise application, with the shape of the array.  In a named
    constant (19.3.1) that result is a VALUE, i.e. the element list a
    constructor states — ``integer, parameter :: c(10) = ishftc(3, b, 5)``
    over a constant ``b`` has ten values — and there is no runtime object to
    call, so the per-element application is the only spelling.

    ``None`` when the call is not elemental, has no array operand (the scalar
    path owns it), or any element cannot be stated: the caller then keeps its
    loud fallback rather than a partly-folded constant.

    A SCALAR operand broadcasts over the array operands, which is the same
    scalar-expansion rule F2018 10.1.4 states for the operators — the element
    count is the array operands' own, never guessed.
    """
    from src.intrinsics import CONSTANT_ELEMENTAL_INTRINSICS as _CEI
    name = (expr.name or "").upper()
    if name not in _CEI:
        return None
    args = [a.expr if isinstance(a, HirCallArg) else a for a in (expr.args or [])]
    # A trailing KIND selector is not an operand of the element-wise
    # application either (F2018 16.9.113): the width belongs to the result,
    # which the ``{w}`` substitution in the runtime name already states.
    args = _drop_kind_selector(name, args,
                               getattr(expr, 'keyword_args', None))
    if not any(_elem_is_array_valued(a, array_shape, const_exprs)
               for a in args):
        return None
    per_arg: List[List[str]] = []
    for a in args:
        values = None
        if _elem_is_array_valued(a, array_shape, const_exprs):
            values = _array_value_text(a, param_values, struct_types, renames,
                                       flags, const_exprs, array_shape,
                                       array_lbound)
        if values is None:
            scalar = resolve_hir_param_expr(a, param_values,
                                            target_cpp_type=target_cpp_type,
                                            struct_types=struct_types,
                                            renames=renames, flags=flags,
                                            const_exprs=const_exprs,
                                            array_shape=array_shape,
                                            array_lbound=array_lbound)
            if scalar is None:
                return None
            values = [scalar]
        per_arg.append(values)
    n = max(len(v) for v in per_arg)
    if any(len(v) not in (1, n) for v in per_arg):
        return None      # operands that are not conformable
    c_name = _intrinsic_runtime_name(name, args, target_cpp_type)
    if c_name is None:
        return None
    parts = [
        f"{c_name}(" + ", ".join(v[k] if len(v) > 1 else v[0]
                                 for v in per_arg) + ")"
        for k in range(n)
    ]
    return "{" + ", ".join(parts) + "}"


def _resolve_array_constructor(expr: HirArrayConstructor, param_values: Optional[Dict[str, str]],
                               struct_types: Optional[Dict[str, list]] = None,
                               renames: Optional[Mapping[str, str]] = None,
                               flags: Optional[TypeMappingFlags] = None,
                               const_exprs: Optional[Mapping[str, HirExpr]] = None,
                               array_shape: Optional[Callable[[str], Optional[list]]] = None,
                               array_lbound: Optional[Callable[[str], Optional[list]]] = None,
                               ) -> Optional[str]:
    """Resolve a PARAMETER array constructor to a C++ initializer list.

    A PARAMETER array is a compile-time named constant with no link-time
    symbol; it materializes as a file-scope constant array whose initializer
    renders as ``{e1, e2, ...}`` (one element per constructor value).
    Every value must itself be a renderable constant — a single non-constant
    value returns ``None`` so the caller keeps its loud fallback instead of
    emitting a wrong constant.  A value may be a structure constructor
    (``t(1)``), so *struct_types* is threaded down like everywhere else, and
    it may be an ac-implied-do (``(achar(i), i=48,57)``, F2018 R772), which
    denotes the SEQUENCE of values its body produces rather than one value.
    """
    parts: List[str] = []
    # F2018 R770 ``[type-spec ::] ac-value-list``: the SPEC states the
    # element type, and each ac-value's value is converted to it (7.4.4.2) —
    # ``[integer :: 2, 2.5]`` is ``[2, 2]``.  Stated only in the VALUES' own
    # types, the brace list had to convert them and C++ REFUSES that as
    # narrowing ("narrowing conversion of '2.5e+0' from 'double' to 'int'",
    # gap_dg_pr69514_2).  The conversion is the explicit one the lowering
    # emits for the same spec (``_apply_constructor_type_spec``, via
    # ``CppStaticCast``), so both producers of a constructor's element list
    # spell the same Fortran rule the same way.
    _spec = getattr(expr, 'type_spec', None)
    _want = (_emit_type_text(_spec)
             if _is_numeric_spec(_spec) else None)
    for elem in expr.elements:
        if isinstance(elem, HirImpliedDo):
            sub = _implied_do_elements(elem, param_values,
                                       struct_types, renames, flags,
                                       const_exprs, array_shape, array_lbound)
            if sub is None:
                return None
            parts.extend(_convert_to(_want, v) for v in sub)
            continue
        if _elem_is_array_valued(elem, array_shape, const_exprs):
            # An ARRAY ac-value contributes ALL its elements, in
            # array-element order (F2018 7.8: an array constructor's elements
            # are its values) — ``(/ x(1:2,2), x(3:4,4) /)`` is four values,
            # not two.  Its value renders as a complete brace list, so the
            # list is taken apart at its own top-level commas rather than
            # re-derived here.
            sub = _array_value_text(elem, param_values, struct_types, renames,
                                    flags, const_exprs, array_shape,
                                    array_lbound)
            if sub is None:
                return None
            parts.extend(sub)
            continue
        s = resolve_hir_param_expr(elem, param_values,
                                   struct_types=struct_types, renames=renames,
                                   flags=flags, const_exprs=const_exprs,
                                   array_shape=array_shape,
                                   array_lbound=array_lbound)
        if s is None:
            return None
        parts.append(_convert_to(_want, s))
    return "{" + ", ".join(parts) + "}"


def _is_numeric_spec(spec: Optional[Any]) -> bool:
    """Whether a constructor's stated ``type-spec`` is a NUMERIC one."""
    if spec is None:
        return False
    from src.cpp_ir.cpp_types import is_numeric_fundamental_cpp_type
    return is_numeric_fundamental_cpp_type(spec)


def _emit_type_text(spec: Any) -> str:
    """The C++ type NAME of a stated ``type-spec``, through the ABI authority."""
    from src.abi.types import type_to_string
    return type_to_string(spec)


def _convert_to(want: Optional[str], text: str) -> str:
    """*text* converted to the stated element type *want* (an explicit cast).

    The same spelling ``CppStaticCast`` renders, for the same reason: a
    braced element list performs no conversion that narrows, while Fortran's
    type-spec conversion (7.4.4.2) is precisely a conversion OF THE VALUE.
    ``want`` of None leaves the text as it is.
    """
    if not want:
        return text
    return f"static_cast<{want}>({text})"


def _array_value_text(expr: Optional[HirExpr],
                      param_values: Optional[Dict[str, str]],
                      struct_types: Optional[Dict[str, list]],
                      renames: Optional[Mapping[str, str]],
                      flags: Optional[TypeMappingFlags],
                      const_exprs: Optional[Mapping[str, HirExpr]] = None,
                      array_shape: Optional[Callable[[str], Optional[list]]] = None,
                      array_lbound: Optional[Callable[[str], Optional[list]]] = None,
                      ) -> Optional[List[str]]:
    """The rendered ELEMENT values of an array-valued ac-value, or ``None``.

    The value is rendered by the same channel a scalar ac-value uses, and the
    result must be a complete brace list: its top-level entries ARE the
    elements (a section's selected run, an element-wise operation's results),
    so they join the constructor's value list directly.
    """
    if isinstance(expr, HirArrayConstructor):
        text = _resolve_array_constructor(expr, param_values, struct_types,
                                          renames, flags, const_exprs,
                                          array_shape, array_lbound)
    elif isinstance(expr, HirVariable) and const_exprs is not None \
            and (expr.name or "").lower() in const_exprs:
        # A WHOLE constant array named as one ac-value.  A named constant's
        # declaration IS its value (F2018 19.3.1), so it contributes that
        # declaration's elements — flat, in array-element order.
        return _constant_array_values(
            const_exprs[(expr.name or "").lower()], const_exprs,
            param_values, struct_types, renames, flags, array_shape,
            array_lbound)
    else:
        text = resolve_hir_param_expr(expr, param_values,
                                      struct_types=struct_types,
                                      renames=renames, flags=flags,
                                      const_exprs=const_exprs,
                                      array_shape=array_shape,
                                      array_lbound=array_lbound)
    if not text or not text.startswith("{") or not text.endswith("}"):
        return None
    return _split_top_level(text[1:-1])


def implied_do_values(node: HirImpliedDo,
                      param_values: Optional[Dict[str, str]],
                      renames: Optional[Mapping[str, str]] = None,
                      flags: Optional[TypeMappingFlags] = None
                      ) -> Optional[List[int]]:
    """The successive do-variable values of an ac-implied-do, or ``None``.

    THE authority for "which values does this implied-DO iterate", shared by
    every consumer that has to produce compile-time values from the construct
    — the PARAMETER-array fold in this module and the module-global
    initializer fold in ``passes/lower_to_cppir`` (which renders its own
    element text but must iterate the same values, or the same constructor
    would hold different values depending only on what it initializes).

    The rule is the standard's own DO iteration (F2018 11.1.7.4.1): the
    values ``v = m1, m1 + m2, ...`` while ``v`` has not passed ``m3`` IN THE
    STRIDE'S DIRECTION.  That is why a descending ``(i, i=3,1,-1)`` yields
    three values and not the zero a Python ``range(start, end + 1, step)``
    would give; ``src/runtime/f2c_implied_do.h::for_each`` (the generated
    code's own generator) walks exactly the same condition at run time.

    ``None`` — never a truncated list — for a non-integer bound, a zero
    stride, or a missing do-variable: the construct is not a compile-time
    quantity then, and every caller keeps its loud fallback rather than
    emitting a short or partly-folded value list.
    """
    if not node.var:
        return None
    start = _int_constant(node.start, param_values, renames, flags)
    end = _int_constant(node.end, param_values, renames, flags)
    # An omitted stride is 1 (F2018 R819: ``[step = ]`` optional).
    step = 1 if node.step is None else \
        _int_constant(node.step, param_values, renames, flags)
    if start is None or end is None or step is None or step == 0:
        return None
    out: List[int] = []
    v = start
    while (v <= end) if step > 0 else (v >= end):
        out.append(v)
        v += step
    return out


def implied_shape_extent(expr: Optional[HirExpr],
                         param_values: Optional[Dict[str, str]] = None,
                         renames: Optional[Mapping[str, str]] = None,
                         flags: Optional[TypeMappingFlags] = None,
                         const_exprs: Optional[Mapping[str, HirExpr]] = None,
                         array_shape: Optional[Callable[[str], Optional[list]]] = None,
                         ) -> Optional[int]:
    """The ELEMENT COUNT an implied-shape array declaration takes from *expr*.

    ``INTEGER, PARAMETER :: p(*) = [7, 11]`` is an IMPLIED-SHAPE array
    (F2018 5.4.7 / R510): the ``*`` is not an assumed size, it is the
    declaration saying "the shape is the value's".  The count is therefore
    the number of elements the value denotes, which is the same quantity the
    element-list renderer walks — one element per ordinary value, plus the
    values each ac-implied-do contributes (F2018 7.8: "an array constructor's
    elements are the values", each ac-implied-do contributing its body's
    values once per iteration).

    ``implied_do_values`` owns WHICH values a DO iterates, so this counts
    through it rather than re-deriving the trip count.  A nested implied-do
    whose bounds name the ENCLOSING do-variable is refused (``None``), not
    multiplied: its per-iteration count is not a constant of the outer
    construct's parameters.

    ``None`` — never a guess — for anything whose count this fold cannot
    state; the caller then keeps whatever it had rather than declaring a
    wrong shape.  A non-constructor array EXPRESSION (``[real :: ([1])] **
    2.0``) is covered by ``_array_element_exprs``, which renders exactly the
    elements such an expression denotes.
    """
    if isinstance(expr, HirArrayConstructor):
        elements = _array_element_exprs(expr, const_exprs, param_values,
                                        renames, struct_types=None,
                                        flags=flags)
        if elements is not None:
            return len(elements)
        total = 0
        for e in expr.elements:
            if e is None:
                return None
            if isinstance(e, HirImpliedDo):
                n = _implied_do_element_count(e, param_values, renames, flags)
                if n is None:
                    return None
                total += n
            else:
                total += 1
        return total
    elements = _array_element_exprs(expr, const_exprs, param_values, renames,
                                    flags=flags)
    if elements is not None:
        return len(elements)
    # An ARRAY-VALUED INQUIRY whose length the standard states: a DIM-less
    # MAXLOC/MINLOC/FINDLOC result is the SUBSCRIPT vector, one element per
    # dimension of its ARRAY operand (F2018 16.9.123/135/76).  The RULE comes
    # from the intrinsic tables, so this fold names no inquiry of its own.
    if isinstance(expr, HirFunctionCall):
        return _array_inquiry_element_count(expr, array_shape)
    return None


def _array_inquiry_element_count(expr: HirFunctionCall,
                                 array_shape: Optional[Callable[[str], Optional[list]]]
                                 ) -> Optional[int]:
    """Length of an ARRAY-valued inquiry's result, when it is a constant.

    Only the DIM-less subscript-vector form is a constant of the operand's
    DECLARATION: with DIM written the result is a reduction over that
    dimension, and without a declared-shape operand the length is unknown.
    """
    from src.intrinsics import ARRAY_INQUIRY_ARRAY_INTRINSICS
    name = (expr.name or "").upper()
    rule = ARRAY_INQUIRY_ARRAY_INTRINSICS.get(name)
    if rule is None or rule[0] != "dim_reduce":
        return None
    if any(str(n).lower() == "dim"
           for (n, _i) in (getattr(expr, 'keyword_args', None) or ())):
        return None
    if not expr.args:
        return None
    arr = expr.args[0]
    node = arr.expr if isinstance(arr, HirCallArg) else arr
    if isinstance(node, HirArrayConstructor):
        # A rank-one constructor: its rank is one by construction (C7110), so
        # the subscript vector has exactly one element.
        return 1
    if isinstance(node, HirVariable) and array_shape is not None:
        dims = array_shape((node.name or "").lower())
        if dims is not None:
            return len(dims)
    return None


def _implied_do_element_count(node: HirImpliedDo,
                              param_values: Optional[Dict[str, str]],
                              renames: Optional[Mapping[str, str]] = None,
                              flags: Optional[TypeMappingFlags] = None
                              ) -> Optional[int]:
    """How many values one ac-implied-do contributes, or ``None``.

    ``len(implied_do_values(...)) * <values per iteration>`` — the body may
    itself hold a nested implied-do, and a nested do is resolved against the
    table WITHOUT the enclosing construct's do-variable, exactly as
    ``_implied_do_elements`` does not yet have it bound at this point.  A
    bound that needs it therefore answers ``None`` and the caller refuses.
    """
    vals = implied_do_values(node, param_values, renames, flags)
    if vals is None:
        return None
    per_iteration = 0
    for item in node.body:
        if item is None:
            return None
        if isinstance(item, HirImpliedDo):
            n = _implied_do_element_count(item, param_values, renames, flags)
            if n is None:
                return None
            per_iteration += n
        else:
            per_iteration += 1
    return len(vals) * per_iteration


def _implied_do_elements(node: HirImpliedDo,
                         param_values: Optional[Dict[str, str]],
                         struct_types: Optional[Dict[str, list]] = None,
                         renames: Optional[Mapping[str, str]] = None,
                         flags: Optional[TypeMappingFlags] = None,
                         const_exprs: Optional[Mapping[str, HirExpr]] = None,
                         array_shape: Optional[Callable[[str], Optional[list]]] = None,
                         array_lbound: Optional[Callable[[str], Optional[list]]] = None,
                         ) -> Optional[List[str]]:
    """The rendered values an ac-implied-do denotes, or ``None``.

    An ac-implied-do is a GENERATOR, not a value: ``(achar(i), i=48,57)``
    denotes the ten characters its body produces, and a constructor's element
    count is the SUM over its values (F2018 7.8: an array constructor's
    elements are the values, each ac-implied-do contributing the values of
    its body for each iteration of its DO).  This is the constant-expression
    half of that rule — the same expansion ``src/lowering/expr_hir`` emits as
    a runtime ``f2c::ido`` for a statement context, except that a named
    constant must carry a VALUE, so the values are produced here and rendered
    as the initializer's element list.  WHICH values the DO iterates is not
    decided here: ``implied_do_values`` owns that rule.

    The do-variable is bound in a COPY of the constant table for the duration
    of the construct (F2018 19.4(6): its scope is the construct).  Two
    consequences are load-bearing and are what the discriminating variant
    asserts: sibling values of one constructor may reuse the name with
    different ranges, and the unit's own variable of that name — the fold's
    table is shared with the whole unit's constant fold — is left untouched
    (the copy is never written back).

    Returns ``None`` for anything the fold cannot state exactly: an
    iteration ``implied_do_values`` refuses, a body value that is not itself
    a constant, or an unrenderable nested construct.  The caller then keeps
    its loud fallback rather than emitting a short or partly-folded constant.
    """
    values = implied_do_values(node, param_values, renames, flags)
    if values is None:
        return None
    out: List[str] = []
    for v in values:
        # The construct's own binding, layered over the unit's table so a
        # bound or a body value may name an enclosing construct's variable
        # (a nested implied-do) as well as any named constant.
        inner: Dict[str, str] = dict(param_values or {})
        inner[node.var] = str(v)
        for item in node.body:
            if item is None:
                return None
            if isinstance(item, HirImpliedDo):
                sub = _implied_do_elements(item, inner, struct_types, renames,
                                           flags, const_exprs, array_shape,
                                           array_lbound)
                if sub is None:
                    return None
                out.extend(sub)
                continue
            # An ARRAY-valued body value contributes ALL its elements per
            # iteration (F2018 7.8), on the same rule the constructor's
            # ac-value list uses.
            if isinstance(item, HirArrayRef) \
                    or isinstance(item, HirArrayConstructor) \
                    or isinstance(item, HirVariable):
                sub = _array_value_text(item, inner, struct_types, renames,
                                        flags, const_exprs, array_shape,
                                        array_lbound)
                if sub is not None:
                    out.extend(sub)
                    continue
            s = resolve_hir_param_expr(item, inner,
                                       struct_types=struct_types,
                                       renames=renames, flags=flags,
                                       const_exprs=const_exprs,
                                       array_shape=array_shape,
                                       array_lbound=array_lbound)
            if s is None:
                return None
            out.append(s)
    return out


def _int_constant(expr: Optional[HirExpr],
                  param_values: Optional[Dict[str, str]],
                  renames: Optional[Mapping[str, str]] = None,
                  flags: Optional[TypeMappingFlags] = None
                  ) -> Optional[int]:
    """The INTEGER value of a constant expression, or ``None``.

    A DO bound is a scalar-INTEGER constant expression (F2018 R819), so a
    value that is not an integer — a REAL bound, or one this fold cannot
    state — answers ``None`` and the caller refuses the whole constant rather
    than truncating a bound the source never asked to truncate.
    """
    v = _value_of(expr, param_values, None, renames, flags)
    return v if isinstance(v, int) else None


def _const_elem_type(target_cpp_type: Optional[Any]) -> Optional[Any]:
    """The ELEMENT type a constant declaration asks for.

    A constant initializer's kind/model questions are properties of the
    DECLARATION's element type whether the declaration is a scalar or an
    ARRAY: ``integer :: a(3) = nint(1.5)`` states the same INTEGER per
    element that ``integer :: s = nint(1.5)`` states for its one value.  The
    caller that has the array type (an explicit-shape component) therefore
    passes it, and every type-reading fold looks through it here rather than
    each re-deriving the unwrap.
    """
    from src.cpp_ir.cpp_types import CppArrayType
    if isinstance(target_cpp_type, CppArrayType):
        return target_cpp_type.element_type
    return target_cpp_type


def _complex_type_name(target_cpp_type: Optional[Any]) -> Optional[str]:
    """The ``f2c_c8``/``f2c_c16`` the declaration asks for, or None.

    A COMPLEX PARAMETER whose initializer is a REAL expression keeps its
    complex-ness (the real part is the expression, the imaginary part is
    zero), so the declaration's type decides the wrapper — the same
    authority the ``{w}`` placeholders in ``FORTRAN_INTRINSIC_TO_C`` read.
    An ARRAY declaration states the same thing per element.
    """
    name = getattr(_const_elem_type(target_cpp_type), 'name', '') or ''
    if name.startswith('f2c_c'):
        return name
    return None


def _as_complex(text: Optional[str],
                target_cpp_type: Optional[Any]) -> Optional[str]:
    """Wrap a rendered REAL value for a COMPLEX declaration (see below).

    Two ways a COMPLEX PARAMETER's initializer reaches here as a real value: a
    real LITERAL, and a reference to a named REAL PARAMETER (LAPACK has both —
    ``czero = 0.0_wp`` and ``chalf = rhalf``).  Both must render as the
    complex form, so the wrapping is one helper rather than a rule applied at
    one of the two.

    A ``f2c_c8`` offers ``(int)`` and ``(f2c_r4, f2c_r4 = 0)``, and a bare
    ``double`` converts to either in one standard conversion of EQUAL rank, so
    ``static f2c_c8 czero = 0.0;`` is an ambiguity error rather than a wrong
    value (crotg/zrotg/clartg/zlartg/clarnd).  Rendering the scalar loses the
    type the declaration stated; this restores it, and leaves an
    already-complex text alone.
    """
    if text is None:
        return None
    cname = _complex_type_name(target_cpp_type)
    if cname is None or text.startswith('f2c_c'):
        return text
    return f"{cname}{{{text}, 0.0}}"


def _char_literal_to_cpp(text: str) -> str:
    """One CHARACTER constant's characters as C++ literal text (with quotes).

    The escaper is ``type_mapping.character_literal_cpp`` — the one authority
    shared with the literal renderer and the reverse reader, so a value
    produced here and a value read back (or produced from an AST literal)
    agree on every byte, control characters included.
    """
    from src.type_mapping import character_literal_cpp
    return character_literal_cpp(text)


def _dict_scope(param_values: Optional[Dict[str, str]],
                renames: Optional[Mapping[str, str]]
                ) -> "_DictScope":
    return _DictScope(param_values or {}, renames)


def _const_char_value(expr: Optional[HirExpr],
                      param_values: Optional[Dict[str, str]],
                      renames: Optional[Mapping[str, str]]
                      ) -> Optional[str]:
    """The CHARACTERS a constant CHARACTER expression denotes, or None.

    The CHARACTER channel of the HIR constant authority
    (``hir.const_expr.character_constant_value``, which resolves literals,
    ``//`` concatenation, sibling named constants and the one-character
    intrinsic family).  It carries a SYMBOL TABLE, which this renderer's
    callers do not hold — ``param_values`` is the only structure they all
    have, so a minimal read-only directory (``_DictScope``) is presented over
    it: a reference is answered by looking the name up in the very table the
    renderer folds ``HirVariable`` against, which keeps the two folds from
    disagreeing about what a name denotes.

    Separate from ``_const_char_literal`` because two questions are asked of
    the same channel: what C++ literal the value renders to, and what the
    value SAYS.  A caller that needs the text — ``SELECTED_CHAR_KIND``'s
    argument is a character-set NAME, which the rule in ``kind_defaults``
    reads as text — must not be handed the quoted C++ spelling.
    """
    from src.hir.const_expr import character_constant_value
    return character_constant_value(expr, _dict_scope(param_values, renames))


def _const_char_literal(expr: HirExpr, param_values: Optional[Dict[str, str]],
                        renames: Optional[Mapping[str, str]]
                        ) -> Optional[str]:
    """The C++ literal text of a constant CHARACTER expression, or None.

    ``_const_char_value`` rendered through the one escaper
    (``type_mapping.character_literal_cpp``, via ``_char_literal_to_cpp``).
    """
    value = _const_char_value(expr, param_values, renames)
    return None if value is None else _char_literal_to_cpp(value)


class _DictScope:
    """Read-only ``hir.const_expr.ConstantScope`` view over the constant table.

    Answers ``lookup``/``lookup_global`` with the symbol the table holds for a
    name, so the HIR constant evaluators' name resolution runs unchanged
    against the renderer's own constant table.  A table entry is the C++ TEXT
    a constant rendered to (an integer numeral, a real literal, or a quoted
    CHARACTER literal), so it is read back to the value it denotes before
    being handed over as a symbol's ``init_value`` — the CHARACTER channel
    then sees characters where a re-read of the C++ text would double every
    backslash.
    """

    def __init__(self, values: Dict[str, str],
                 renames: Optional[Mapping[str, str]] = None) -> None:
        self._values = values
        self._renames = renames or {}

    def _symbol(self, name: str) -> Optional[HirSymbol]:
        from src.type_mapping import (cpp_literal_payload,
                                      fortran_literal_text)
        key = (name or "").lower()
        text = self._values.get(key)
        if text is None:
            declared = self._renames.get(key)
            if declared:
                text = self._values.get(declared)
        if text is None:
            return None
        payload = cpp_literal_payload(text)
        if payload is not None:
            # Re-spelled as a FORTRAN literal — the reading the constant
            # evaluator's literal branch performs.  Handing it the C++ text
            # instead would make it read the escapes as characters and double
            # every backslash (a table entry is the C++ text a sibling
            # constant rendered to).
            init: HirExpr = HirLiteral(value=fortran_literal_text(payload),
                                       lit_type="CHARACTER")
        else:
            init = HirLiteral(value=text, lit_type="INTEGER")
        return HirSymbol(name=key, cpp_name=key, is_parameter=True,
                         init_value=init)

    def lookup(self, name: str) -> Optional[HirSymbol]:
        return self._symbol(name)

    def lookup_global(self, name: str) -> Optional[HirSymbol]:
        return self._symbol(name)


def _resolve_literal(expr: HirLiteral, target_cpp_type: Optional[Any], param_values: Optional[Dict[str, str]],
                     renames: Optional[Mapping[str, str]] = None) -> Optional[str]:
    """Resolve a HirLiteral to its C++ literal text."""
    lit_type = (expr.lit_type or "").upper()
    value = expr.value
    if lit_type == "HOLLERITH":
        return _resolve_hollerith(expr, target_cpp_type)
    if lit_type == "CHARACTER":
        # One spelling for the constant text, shared with the ``//`` /
        # ``CHAR``-family folds below (see ``_char_literal_to_cpp``).
        return _const_char_literal(expr, param_values, renames)
    if lit_type in ("COMPLEX", "DOUBLE_COMPLEX"):
        # Both spellings are a complex literal: the parser states the KIND
        # from the components (F2018 7.6), so ``(0.0_dp, 0.0_dp)`` arrives
        # as DOUBLE_COMPLEX — and reading only the default-kind spelling
        # rendered the component NODES as text, which is not C++.
        if isinstance(value, (list, tuple)) and len(value) >= 2:
            re_str = resolve_hir_param_expr(value[0], param_values,
                                            renames=renames)
            im_str = resolve_hir_param_expr(value[1], param_values,
                                            renames=renames)
            if re_str is not None and im_str is not None:
                cname = _complex_type_name(target_cpp_type) or "f2c_c8"
                return f"{cname}{{{re_str}, {im_str}}}"
    rendered = literal_to_cpp(lit_type, value)
    if rendered is not None and lit_type in ("REAL", "DOUBLE", "INTEGER"):
        # A BOZ literal constant has no type (F2018 7.4.6): its bits are what
        # the CONSUMING construct says they are, so wrapping it in a COMPLEX
        # here would state a value (the integer, as a real part) the source
        # never wrote.  The conversion that consumes it supplies the meaning
        # (``_resolve_call``'s BOZ substitution).
        if getattr(expr, 'boz', False):
            return rendered
        return _as_complex(rendered, target_cpp_type)
    # Unknown literal kinds fall back to the raw value, matching the
    # historical HIR renderer; the scalar core itself returns None (no
    # speculative rendering) for the AST path.
    return rendered if rendered is not None else str(value)


def _resolve_hollerith(expr: HirLiteral, target_cpp_type: Optional[Any]) -> Optional[str]:
    """Resolve a HOLLERITH literal via ``f2c::hollerith<T>``.

    Payload extraction and the wrapper type name come from the type-mapping
    authority (``hollerith_chars`` / ``hollerith_type_name`` in
    ``src/type_mapping.py``); this function only picks the element template
    type and escapes the payload for the C++ string literal.
    """
    from src.type_mapping import hollerith_chars, hollerith_type_name
    chars = hollerith_chars(str(expr.value))
    if chars is None:
        return str(expr.value)
    template_type = "f2c_i4"   # the CHARACTER payload's storage slice
    if target_cpp_type is not None:
        ct = target_cpp_type
        if hasattr(ct, 'element_type'):
            ct = ct.element_type
        if hasattr(ct, 'name') and ct.name:
            template_type = ct.name
    chars = chars.replace("\\", "\\\\").replace('"', '\\"')
    return f'{hollerith_type_name(template_type)}("{chars}")'


def _has_non_constexpr_dep(expr: Optional[HirExpr], param_values: Optional[Dict[str, str]],
                           renames: Optional[Mapping[str, str]] = None) -> bool:
    """True when *expr* references a named constant not yet resolved."""
    if expr is None:
        return False
    if isinstance(expr, HirVariable):
        return _param_lookup(param_values, expr.name.lower(), renames) is None
    if isinstance(expr, HirBinaryOp):
        return (_has_non_constexpr_dep(expr.left, param_values, renames)
                or _has_non_constexpr_dep(expr.right, param_values, renames))
    if isinstance(expr, HirUnaryOp):
        return _has_non_constexpr_dep(expr.operand, param_values, renames)
    return False


def _resolve_binary(expr: HirBinaryOp, param_values: Optional[Dict[str, str]],
                    target_cpp_type: Optional[Any] = None,
                    renames: Optional[Mapping[str, str]] = None,
                    flags: Optional[TypeMappingFlags] = None
                    ) -> Optional[str]:
    """Resolve a constant HirBinaryOp to its folded C++ literal."""
    if (expr.op or "").strip() == "//":
        # CHARACTER concatenation is the OTHER domain of a constant binary
        # expression, and the numeric fold below cannot answer it (``//`` is
        # not in the integer operator set, so this used to fall through to a
        # None initializer and the whole named constant lost its declaration).
        # Both operands are evaluated as constant CHARACTER expressions by the
        # HIR authority — the same one every other constant domain goes
        # through, so ``'a'//achar(47)`` folds without a text round-trip
        # through either operand's rendering.
        return _const_char_literal(expr, param_values, renames)
    if _has_non_constexpr_dep(expr, param_values, renames):
        return None
    v = _binary_value(expr, param_values, target_cpp_type, renames, flags)
    return None if v is None else str(v)


def _resolve_unary(expr: HirUnaryOp, param_values: Optional[Dict[str, str]],
                   target_cpp_type: Optional[Any] = None,
                   renames: Optional[Mapping[str, str]] = None,
                   flags: Optional[TypeMappingFlags] = None
                   ) -> Optional[str]:
    """Resolve a constant HirUnaryOp to its folded C++ literal."""
    op = expr.op.strip()
    # Only the sign operators fold to a NUMBER.  A unary node is also how the
    # parser spells ``.NOT.``, and its result is a logical, not the operand's
    # value — answering the operand here would be silently wrong rather than
    # merely unresolved.
    if op not in ("+", "-"):
        return None
    v = _value_of(expr.operand, param_values, target_cpp_type, renames, flags)
    if v is None:
        return None
    return str(-v if op == "-" else v)


# Bit operations whose C++ runtime helper is TEMPLATED on the operand type
# (see common.h).  In a constant expression the operand is often a bare
# literal, so deduction picks `int` and the fold happens at 32 bits —
# `NOT(0)` then `ISHFT(...,1)`/`ISHFT(...,-1)` yielded 2**31-1 where the
# declared INTEGER(8) gives 2**63-1.  These are rendered with the DECLARED
# type as an explicit template argument.
_BITOP_TEMPLATED = {"NOT": "bit_not", "AND": "bit_and", "OR": "bit_or",
                    "XOR": "bit_xor", "IAND": "bit_iand", "IOR": "bit_ior",
                    "IEOR": "bit_ieor", "ISHFT": "ishft", "BTEST": "btest",
                    "IBCLR": "ibclr", "IBSET": "ibset"}


def _resolve_reshape(expr: HirFunctionCall,
                     param_values: Optional[Dict[str, str]],
                     struct_types: Optional[Dict[str, list]],
                     renames: Optional[Mapping[str, str]],
                     flags: Optional[TypeMappingFlags],
                     array_shape: Optional[Callable[[str], Optional[list]]],
                     target_cpp_type: Optional[Any] = None,
                     ) -> Optional[str]:
    """``RESHAPE(SOURCE, SHAPE[, PAD])`` as an element list, or ``None``.

    The result is the SOURCE sequence (F2018 16.9.168): elements are taken in
    array-element order, truncated or padded to ``PRODUCT(SHAPE)``.  ORDER is
    not modelled — a permuted result is a different value this fold cannot
    state, so such a call keeps the loud fallback rather than guessing.

    *target_cpp_type* is the DECLARATION's type.  When it names an array of a
    different type than the source's elements, every element is converted —
    F2018 7.8 ¶3 makes an array constructor's ac-values take the declared
    type, and a declaration's initializer is that same conversion (10.2.1.3).
    Leaving them at their written types emitted REAL literals into an INTEGER
    array: ``integer :: a(4) = reshape((/(rz,i=1,4)/), (/4/))`` with a REAL
    named constant ``rz`` produced ``= {0.0e0, ...}``, which C++ REFUSES — a
    braced initializer list may not narrow.  MYSTRAN's MODEL_STUF.cpp failed
    to compile on exactly that line (EMG_IFE / EMG_IWE).
    """
    if not expr.args or len(expr.args) > 3:
        return None
    from src.hir.nodes import HirCallArg as _HCA
    nodes = [a.expr if isinstance(a, _HCA) else a for a in expr.args]
    if nodes[0] is None or nodes[1] is None:
        return None
    # SOURCE elements — through the ELEMENT-LIST renderer, the same one every
    # other array-valued constant uses (``_array_value_text``), so an
    # ac-value that is itself an ARRAY contributes all its elements and an
    # ac-implied-do contributes the sequence its body produces.  Rendering
    # each ac-value as one scalar (what this loop used to do) put a nested
    # constructor's or an elemental call's whole brace list in ONE slot, so
    # the sequence was short and the constant kept the runtime fallback —
    # which stands at namespace scope as a capture-default lambda
    # (measured: gap_dg_reshape_2's ``reshape([[..],[..],max(..)], [132,3])``).
    src = nodes[0]
    elements = _array_value_text(src, param_values, struct_types, renames,
                                 flags)
    if elements is None:
        return None
    elems: List[str] = elements
    # SHAPE, as the integer list it renders to (a literal constructor, a
    # parameter name, or ``SHAPE(<declared array>)`` — all brace lists of
    # integer literals).
    shape_str = resolve_hir_param_expr(nodes[1], param_values,
                                       struct_types=struct_types,
                                       renames=renames, flags=flags,
                                       array_shape=array_shape)
    if shape_str is None:
        return None
    dims = _brace_int_list(shape_str)
    if not dims or any(d < 0 for d in dims):
        return None
    total = 1
    for d in dims:
        total *= d
    pad = None
    if len(nodes) == 3:
        pad = resolve_hir_param_expr(nodes[2], param_values,
                                     struct_types=struct_types,
                                     renames=renames, flags=flags,
                                     array_shape=array_shape)
        if pad is None:
            return None
    out = elems[:total]
    if len(out) < total:
        if pad is None:
            return None
        out.extend([pad] * (total - len(out)))
    out = _convert_elements_to(out, target_cpp_type, flags)
    return "{" + ", ".join(out) + "}"


def _convert_elements_to(elems: List[str],
                         target_cpp_type: Optional[Any],
                         flags: Optional[TypeMappingFlags]) -> List[str]:
    """Convert rendered element text to the DECLARED element type.

    F2018 7.8 ¶3: an array constructor's ac-values are converted to the
    declared type by intrinsic assignment (10.2.1.3).  A declaration whose
    initializer is such a constructor performs the same conversion, and the
    generated C++ must carry it explicitly: a braced initializer list refuses
    a narrowing conversion, so an INTEGER array initialized from REAL values
    cannot compile at all (``{0.0e0, ...}`` into ``f2c_i4``).

    Only an ARITHMETIC conversion is spelled here — a cast to the target's C++
    type.  Elements whose text is not a plain numeric literal (a brace list, a
    runtime call, a string) are left alone: they are not one scalar value this
    expression-level rewrite can restate, and inventing a cast for them would
    change a shape rather than convert a value.
    ``None`` target (a caller with no declaration type in hand) converts
    nothing, which is the behaviour before this rule existed.
    """
    elem_type = _const_elem_type(target_cpp_type)
    if elem_type is None:
        return elems
    from src.cpp_ir.cpp_types import is_numeric_fundamental_cpp_type
    if not is_numeric_fundamental_cpp_type(elem_type):
        return elems
    import re as _re
    # A plain C++ numeric literal, optionally signed and suffixed.  Anything
    # else (``{...}``, ``f2c::call(...)``, a quoted string) is not one scalar
    # literal and keeps its text.
    _NUM = _re.compile(r'^[+-]?(?:\d+\.?\d*(?:[eE][+-]?\d+)?'
                       r'|\.\d+(?:[eE][+-]?\d+)?)[fFlLuU]*$')
    type_name = getattr(elem_type, 'name', '') or ''
    if not type_name:
        return elems
    target_is_int = type_name.startswith(('f2c_i', 'int'))
    out: List[str] = []
    for e in elems:
        t = e.strip()
        if not _NUM.match(t):
            out.append(e)
            continue
        # An alreadymatching spelling needs no cast: an INTEGER literal stays
        # an INTEGER literal, and only a REAL literal can narrow into one.
        has_point = '.' in t or 'e' in t.lower()
        if has_point != target_is_int:
            out.append(e)
            continue
        out.append(f"static_cast<{type_name}>({t})")
    return out


def _brace_int_list(text: str) -> Optional[List[int]]:
    """The integers of a rendered brace list (``{3, 3}``), or ``None``."""
    t = text.strip()
    if not (t.startswith("{") and t.endswith("}")):
        return None
    body = t[1:-1].strip()
    if not body:
        return []
    try:
        return [int(p) for p in body.split(",")]
    except ValueError:
        return None


def _dim_selector(arg: Any) -> Optional[int]:
    """The 1-based DIM argument of an inquiry call, or None.

    A DIM is a scalar integer expression, so it is read from the argument's
    literal form (optionally wrapped in a call arg) and from a named
    constant that the caller already folded.
    """
    node = arg.expr if isinstance(arg, HirCallArg) else arg
    if isinstance(node, HirLiteral) and node.lit_type == "INTEGER":
        try:
            return int(node.value)
        except (TypeError, ValueError):
            return None
    return None


def _transfer_int_constant(expr: HirFunctionCall,
                           target_cpp_type: Optional[Any],
                           param_values: Optional[Dict[str, str]] = None,
                           renames: Optional[Mapping[str, str]] = None,
                           flags: Optional[TypeMappingFlags] = None
                           ) -> Optional[int]:
    """``TRANSFER(SOURCE, MOLD)`` folded to an INTEGER constant, or None.

    The result has the MOLD's type (F2018 16.9.109), so the width the bit
    copy is read at is the RESULT type's — the declaration the fold is
    rendering for when it states one, else the type the expression was
    resolved with (``HirExpr.cpp_type``, filled by ExprTypeResolutionPass).

    Only an exact statement is made, and only at EQUAL widths: the source's
    bits, read as an INTEGER of that same width.  A LOGICAL source becomes
    its representation in ``f2c_l4`` (1 or 0), an INTEGER constant is
    itself, and a REAL constant is its IEEE bit pattern
    (``TRANSFER(1.0/3.0, 1)`` is the int32 holding that float).  A width
    mismatch would need padding/truncation the width alone cannot state, an
    array or non-constant source has no bit pattern here, and a
    non-INTEGER result is not this fold — all of those answer None and keep
    the runtime call.
    """
    import struct

    from src.cpp_ir.cpp_types import (is_float_cpp_type, is_integer_cpp_type)
    rtype = (target_cpp_type if target_cpp_type is not None
             else getattr(expr, 'cpp_type', None))
    if not is_integer_cpp_type(rtype):
        return None
    width = getattr(rtype, 'size', 0) or 0
    if width <= 0:
        return None
    _arg0 = expr.args[0]
    src: Optional[HirExpr] = (_arg0.expr if isinstance(_arg0, HirCallArg)
                              else _arg0)
    if src is None:
        return None
    default_width = getattr(flags, 'int_width', 0) if flags is not None else 0
    default_width = default_width or 4
    src_type = getattr(src, 'cpp_type', None)
    src_is_float = is_float_cpp_type(src_type)
    lit_type = (src.lit_type or "").upper() if isinstance(src, HirLiteral) \
        else ""
    value: Union[int, float]
    if lit_type == "LOGICAL" and isinstance(src, HirLiteral):
        raw = src.value
        if isinstance(raw, bool):
            value = 1 if raw else 0
        elif isinstance(raw, str):
            spelled = raw.strip().strip(".").upper()
            if spelled in ("TRUE", "T"):
                value = 1
            elif spelled in ("FALSE", "F"):
                value = 0
            else:
                return None
        else:
            return None
        src_width = default_width
    elif src_is_float or is_integer_cpp_type(src_type) \
            or lit_type == "INTEGER":
        _v = _value_of(src, param_values, None, renames, flags)
        if not isinstance(_v, (int, float)):
            return None
        value = _v
        src_width = getattr(src_type, 'size', 0) or 0
        if src_width <= 0:
            # A literal whose resolved type is absent: its own KIND suffix
            # (or the build's default width for an unspelled one).
            src_width = split_literal_kind_suffix(
                str(getattr(src, 'value', '')).strip())[1] or default_width
    else:
        return None
    if src_width != width:
        return None
    if src_is_float:
        if width not in (4, 8):
            return None
        bits = struct.pack("<f" if width == 4 else "<d", float(value))
        return int.from_bytes(bits, "little", signed=True)
    return int(value)


def _intrinsic_runtime_name(name: str, args: Any,
                            target_cpp_type: Optional[Any]) -> Optional[str]:
    """The C++ helper a constant fold renders intrinsic call *name* with.

    ``None`` when the intrinsic table has no entry for it, or when the entry's
    ``{w}`` width placeholder cannot be resolved.

    A GENERIC intrinsic's helper follows its OPERANDS' type, not the name
    alone: ``MAX('a','b')`` is a CHARACTER reduction and the flat table's
    ``f2c::max_double`` cannot take it.  The ONE authority for that choice is
    ``intrinsics.TYPE_DIRECTED_INTRINSICS``, asked through the same
    ``type_directed_runtime_name`` the statement path uses — so a constant
    fold and a run-time expression cannot spell one call differently.  An
    operand here may be a bare HirLiteral (no ``cpp_type``), whose Fortran
    type is still a fact: CHARACTER is keyed directly, INTEGER as "int".

    A table entry may also carry a ``{w}`` placeholder for a helper whose
    result or operand kind is the file's DEFAULT kind (the bit family, LEN,
    NINT, FLOOR, ...).  In a PARAMETER the width is the DECLARATION's, so it
    is resolved from *target_cpp_type* — the declaration is the authority for
    the constant's kind.  Resolving here rather than building a name keeps one
    authority: the table (``runtime_name`` does the same substitution for
    statement expressions).

    Shared by the scalar renderer (``_resolve_call``) and the ELEMENT-WISE one
    (``_resolve_elemental_call``): both state the same call for the same
    intrinsic, so the name may not be derived twice.
    """
    c_name = FORTRAN_INTRINSIC_TO_C.get(name)
    if not c_name:
        return None
    from src.intrinsics import type_directed_runtime_name as _tdn
    _keys: List[Optional[str]] = []
    for _a in args:
        _an = _a.expr if isinstance(_a, HirCallArg) else _a
        _ct = getattr(_an, 'cpp_type', None)
        if _ct is not None:
            from src.intrinsics import type_key_of_cpp_type as _tkc
            _keys.append(_tkc(_ct))
        else:
            _lt = (getattr(_an, 'lit_type', '') or '').upper()
            _keys.append({"CHARACTER": "char", "INTEGER": "int"}.get(_lt))
    for _key in _keys:
        _td = _tdn(name, _key) if _key else None
        if _td is not None:
            c_name = _td
            break
    if '{w}' in c_name and target_cpp_type is not None:
        tn = getattr(_const_elem_type(target_cpp_type), 'name', '') or ''
        if tn:
            # The name is `<prefix><width>` — f2c_i4, f2c_r8, f2c_i8 — so the
            # width is its TRAILING digit run, not every digit in the name.
            m = re.search(r'(\d+)$', tn)
            if m:
                c_name = c_name.replace('{w}', m.group(1))
    if '{w}' in c_name:
        return None   # an unresolved width must not reach the C++ text
    return c_name


def _resolve_call(expr: HirFunctionCall, param_values: Optional[Dict[str, str]],
                  target_cpp_type: Optional[Any] = None,
                  struct_types: Optional[Dict[str, list]] = None,
                  renames: Optional[Mapping[str, str]] = None,
                  flags: Optional[TypeMappingFlags] = None,
                  array_shape: Optional[Callable[[str], Optional[list]]] = None,
                  array_lbound: Optional[Callable[[str], Optional[list]]] = None,
                  ) -> Optional[str]:
    """Resolve an intrinsic function call in a constant expression."""
    name = (expr.name or "").upper()
    # ── SHAPE / RESHAPE (F2018 16.9.163 / 16.9.168) ──
    # Both are transformational intrinsics a constant expression may use, and
    # RESHAPE is the ordinary way an array PARAMETER is written with a rank
    # above one.  Without them the whole constant had no value, so the
    # declaration was dropped and every reference named nothing.
    #
    # SHAPE of a named array is a property of its DECLARATION, answered by
    # ``array_shape`` — which is also what makes the self-referential form
    # ``a = RESHAPE([...], SHAPE(a))`` fold: the shape asked for is the shape
    # being declared.
    if name == "SHAPE" and array_shape is not None and len(expr.args) == 1:
        _arg = expr.args[0]
        _node = _arg.expr if isinstance(_arg, HirCallArg) else _arg
        if isinstance(_node, HirVariable):
            _dims = array_shape(_node.name.lower())
            if _dims is not None:
                return "{" + ", ".join(str(int(d)) for d in _dims) + "}"
        return None
    # LBOUND / UBOUND are the same kind of inquiry: the BOUNDS of a named
    # array are properties of its DECLARATION (F2018 16.9.109 / 16.9.113), so
    # ``integer, parameter :: upper(2) = ubound(f)`` is a constant with a
    # value whenever ``f`` has an explicit shape.  Without the fold the
    # constant lost its value and the declaration was dropped, leaving every
    # reference undeclared (measured: gap_dg_bound_simplification_1).
    if name in ("LBOUND", "UBOUND") and array_shape is not None \
            and expr.args:
        _arg = expr.args[0]
        _node = _arg.expr if isinstance(_arg, HirCallArg) else _arg
        if isinstance(_node, HirVariable):
            _dims = array_shape(_node.name.lower())
            _lbs = (array_lbound(_node.name.lower())
                    if array_lbound is not None else None)
            if _dims is not None:
                if _lbs is None or len(_lbs) < len(_dims):
                    _lbs = [1] * len(_dims)
                if name == "LBOUND":
                    _vals = [int(v) for v in _lbs]
                else:
                    _vals = [int(lo) + int(d) - 1
                             for lo, d in zip(_lbs, _dims)]
                if len(expr.args) > 1:
                    _sel = _dim_selector(expr.args[1])
                    if _sel is None or not (1 <= _sel <= len(_vals)):
                        return None
                    return str(_vals[_sel - 1])
                return "{" + ", ".join(str(v) for v in _vals) + "}"
        return None
    if name == "RESHAPE":
        # Not gated on ``array_shape``: that callable answers the DECLARED
        # shape of an array NAME, which only ``SHAPE(a)`` needs.  A literal
        # SHAPE — ``reshape((/1.0,2.0,3.0,4.0/), (/2,2/))``, the ordinary
        # way a component's rank-N default is written — is folded from its
        # own arguments, and requiring the callable made the fold report
        # nothing, leaving the runtime call in a member initializer where no
        # constant can bind (the declared type then refused it: measured
        # gap_dg_typebound_operator_15's ``r = reshape(...)`` component).
        # ``_resolve_reshape`` receives whatever the caller has; an
        # unresolvable SHAPE still answers None, which is the same loud
        # fallback as before.
        return _resolve_reshape(expr, param_values, struct_types, renames,
                                flags, array_shape,
                                target_cpp_type=target_cpp_type)
    # ── TRANSFER onto a CHARACTER result (F2018 16.9.109) ──
    # A transformational intrinsic whose value is fully determined by its
    # operands, so ``character(3) :: c = transfer('abcde', s)`` is a legal
    # component default (F2018 7.5.4.2) and a legal PARAMETER value.
    # Without this fold the declaration was rendered as the runtime call
    # ``f2c::transfer(...)`` — a non-constant, and one no f2c::array member
    # initializer can bind — so the member/constant silently held nothing.
    #
    # The CHARACTER half of the rule (16.9.109 p3) says the result has the
    # MOLD's type and shape and receives the source characters as if by
    # character assignment: blank-padded or truncated to that length.  A
    # declaration initialized with the result must conform to the mold, so
    # ``target_cpp_type`` states the same CHARACTER type and shape; a target
    # that is not CHARACTER, or a source/mold that is not a constant
    # CHARACTER value (the bit-reinterpretation form), is not this case and
    # keeps the runtime rendering it had.
    if name == "TRANSFER" and target_cpp_type is not None \
            and len(expr.args) == 2:
        from src.cpp_ir.cpp_types import CppArrayType, CppStringType
        _tnode = [a.expr if isinstance(a, HirCallArg) else a
                  for a in expr.args]
        src_chars = _const_char_value(_tnode[0], param_values, renames)
        mold_chars = _const_char_value(_tnode[1], param_values, renames)
        if src_chars is not None and mold_chars is not None:
            _is_array = isinstance(target_cpp_type, CppArrayType)
            elem = target_cpp_type.element_type if _is_array \
                else target_cpp_type
            if isinstance(elem, CppStringType) and not elem.deferred \
                    and elem.length > 0:
                _shape = (getattr(target_cpp_type, 'extents', None) or ["1"]) \
                    if _is_array else ["1"]
                _counts = []
                for _e in _shape:
                    try:
                        _n = int(str(_e))
                    except (TypeError, ValueError):
                        return None
                    if _n < 0:
                        return None
                    _counts.append(_n)
                _total = elem.length
                for _n in _counts:
                    _total *= _n
                _chars = src_chars
                if len(_chars) < _total:
                    _chars = _chars + " " * (_total - len(_chars))
                elif len(_chars) > _total:
                    _chars = _chars[:_total]
                _L = elem.length
                if not _is_array:
                    return _char_literal_to_cpp(_chars)
                return "{" + ", ".join(
                    _char_literal_to_cpp(_chars[i:i + _L])
                    for i in range(0, _total, _L)) + "}"
        return None
    # ── TRANSFER onto an INTEGER result: the bit copy of a CONSTANT ──
    # With a scalar INTEGER or LOGICAL source and an INTEGER result of the
    # same width, TRANSFER is the source's bit pattern read as that integer
    # (F2018 16.9.109): an INTEGER constant transfers to itself, and a
    # LOGICAL constant to 1 or 0 — the representation this runtime's
    # ``f2c_l4`` holds, and the one the reference compiler produces (gfortran
    # folds ``CASE(TRANSFER(.TRUE., K))`` to ``case 1:``).  A CASE value must
    # be a constant expression, so without this fold the label rendered as
    # the runtime call ``f2c::transfer(true, k)``, which no C++ ``case``
    # accepts (measured: gap_dg_predict-3, gap_dg_transfer_simplify_1).
    #
    # Only what the fold can state EXACTLY is folded: a literal source whose
    # width equals the result's.  A width mismatch (padding/truncation), an
    # array source, a non-literal source and a non-INTEGER result keep the
    # runtime call.
    if name == "TRANSFER" and len(expr.args) >= 2:
        _tv = _transfer_int_constant(expr, target_cpp_type, param_values,
                                     renames, flags)
        if _tv is not None:
            return str(_tv)
    # A STRUCTURE CONSTRUCTOR is not a call at all — the parser spells
    # ``t(a=1)`` the same way it spells a function call, and the derived type
    # is what tells them apart.  Its value is an aggregate initializer, one
    # element per component in the type's declaration order; the binding rule
    # is the shared authority (``src/hir/struct_ctor``) the expression
    # lowering uses, so a constructor folded here and one emitted there order
    # their components identically.  Any component the fold cannot render
    # returns None and the caller keeps its loud fallback — never a partial
    # constant that would silently drop the named constant's value.
    # The table is keyed by the C++ struct name (the same name the definition
    # was registered under), so the lookup goes through the ABI authority too
    # — a type named like a C library tag (``file_handle``) is keyed escaped.
    from src.abi.mangle import derived_type_name
    _sname = derived_type_name((expr.name or "").lower())
    _members = (struct_types or {}).get(_sname)
    if _members is not None:
        from src.hir.struct_ctor import (nest_component_values,
                                         ordered_component_values)
        values = ordered_component_values(
            expr.args, _members, getattr(expr, 'keyword_args', None) or [])

        def render(value: Any) -> Optional[str]:
            # An element that is already C++ text is the rendered default of a
            # component no actual initialized; otherwise it is an HIR
            # expression — possibly another structure constructor, so the
            # table is threaded down rather than dropped.  A nested list is
            # the EXTENDS parent member's own initializer (the C++ struct
            # groups the parent's components into one member).
            if isinstance(value, list):
                inner = [render(v) for v in value]
                if any(v is None for v in inner):
                    return None
                return "{" + ", ".join(str(v) for v in inner) + "}"
            if isinstance(value, str):
                return value
            # An ARRAY-valued component (``vec3((/1.,2.,3./))``) cannot be
            # stated by this fold: its rendered form here is a brace list,
            # and a brace list is not a C++ expression.  That was invisible
            # while the struct stayed an AGGREGATE (the list fed aggregate
            # initialization directly, where the surrounding declaration
            # supplies the type), but a struct with an array component gets a
            # CONSTRUCTOR (emitter's ``_structure_ctor_members``), so
            # ``vec3{{1.,2.,3.}}`` became a call whose template parameter
            # cannot be deduced from a braced-init-list — no candidate at all
            # (measured: gap_dg_derived_comp_array_ref_5's
            # ``type(vec3),parameter :: v1 = vec3((/ 1.0, 2.0, 3.0 /))``).
            # This renderer cannot spell the container (its element type and
            # rank are the typed node's, and LOWERING is the layer that
            # spells them — the same reason the call-argument path below
            # declines), so it answers None and the caller falls back to its
            # own authority, exactly as for any other unfoldable initializer.
            from src.cpp_ir.cpp_types import CppArrayType as _CATcomp
            if isinstance(getattr(value, 'cpp_type', None), _CATcomp):
                return None
            return resolve_hir_param_expr(value, param_values,
                                          struct_types=struct_types,
                                          renames=renames, flags=flags)

        parts = [render(v) for v in
                 nest_component_values(values, getattr(_members, "layout", ()))]
        if any(p is None for p in parts):
            return None
        # The TYPE name is part of the initializer.  An aggregate's brace
        # list is the VALUE, but a container whose only member is the element
        # buffer (``f2c::farrs``, what an explicit-shape component array is)
        # cannot take the brace-elided form ``{ {..}, {..} }`` — C++ reads
        # the inner braces as that member's own initializer list and rejects
        # the third element ("too many initializers").  Spelling each
        # element's type makes the list unambiguous for every container and
        # is the same value, so one rendering serves a scalar component, an
        # array component and a file-scope PARAMETER alike.
        return _sname + "{" + ", ".join(str(p) for p in parts) + "}"
    # SELECTED_REAL_KIND / SELECTED_INT_KIND: compile-time kind-selection
    # intrinsics (F2008 13.7.137/13.7.99) — folded by the one rule in
    # kind_defaults, shared with the parser and the HIR constant evaluator so
    # the same P yields the same kind everywhere.  LSQ_MYSTRAN declares
    # ``dp = SELECTED_REAL_KIND(12,60)`` → 8.
    if name in ("SELECTED_REAL_KIND", "SELECTED_INT_KIND"):
        p = _first_int_arg(expr, param_values, renames)
        if p is not None:
            from src.kind_defaults import select_kind_from_precision
            # The RANGE half of SELECTED_REAL_KIND is significant:
            # ``SELECTED_REAL_KIND(6, 300)`` is 8, not 4.
            r = _nth_int_arg(expr, 1, param_values, renames) \
                if name == "SELECTED_REAL_KIND" else None
            k = select_kind_from_precision(name, p, r)
            if k is not None:
                return str(k)
        return None
    # KIND(literal) — F2018 16.9.100.  The literal's own type decides, by the
    # one rule in ``kind_defaults``.  This is the third consumer of that rule
    # (the parser folds it onto the AST, ``hir.const_expr`` while resolving a
    # declaration's kind selector) and the one that was missing: a constant
    # defined by KIND is the ordinary way to declare a kind parameter
    # (``integer, parameter :: dp = kind(1.0d0)``), and without the fold the
    # whole reference stayed the runtime call ``f2c::kind(1.0e0)`` — a
    # non-constant, so ``REAL(dp)`` was left at the build's DEFAULT width
    # (f2c_r4) while the native side that defines the entity it is passed to
    # used the declared one.  Measured: a duplicate of the derived value
    # truncated where the real one did not.
    #
    # The value is folded HERE rather than left to the C++ compiler's
    # ``constexpr f2c::kind(double)`` because a literal carrying only the
    # DEFAULT kind must follow the build flags (-fdefault-real-8 makes
    # KIND(1.e0) 8), and ``target_cpp_type`` is the declaration's own storage
    # type — the authority for this constant's kind.
    if name == "KIND":
        if expr.args and target_cpp_type is not None:
            arg = expr.args[0]
            node = arg.expr if isinstance(arg, HirCallArg) else arg
            if isinstance(node, HirLiteral):
                from src.kind_defaults import kind_of_literal
                _k = kind_of_literal(str(node.lit_type),
                                     int(node.kind or 0))
                if _k is not None:
                    # A default-kind literal resolves against the DECLARATION:
                    # its trailing width digit IS that default on this build.
                    if not _k:
                        _m = re.search(
                            r'(\d+)$',
                            getattr(_const_elem_type(target_cpp_type),
                                    'name', '') or '')
                        _k = int(_m.group(1)) if _m else None
                    if _k:
                        return str(_k)
            elif isinstance(node, HirFunctionCall):
                # ``KIND(<inquiry>(..., KIND=k))`` — an inquiry's KIND= IS its
                # result's kind type parameter (F2018 16.9.45 for COUNT,
                # 16.9.109 for SIZE), so the selector answers the question and
                # no default applies.  Without this the whole expression stayed
                # unfolded and the constant took the build's DEFAULT width —
                # ``kind(count(z>0, kind=1))`` answered 4
                # (measured: gap_dg_zero_sized_8).
                _kw = {str(n).lower(): _i
                       for (n, _i) in (getattr(node, 'keyword_args', None)
                                       or ())}
                if "kind" in _kw:
                    _nargs = list(getattr(node, 'args', None) or [])
                    if 0 <= _kw["kind"] < len(_nargs):
                        _ksel: Any = _nargs[_kw["kind"]]
                        _ksel = (_ksel.expr if isinstance(_ksel, HirCallArg)
                                 else _ksel)
                        # No scope is threaded here; a KIND= is an integer
                        # SELECTOR, and the literal form (``kind=1``) is what
                        # the standard's own examples use.  A selector written
                        # as a named constant resolves to None and the
                        # expression stays unfolded rather than guessing.
                        _sel_val = getattr(_ksel, 'value', None)
                        if isinstance(_sel_val, int):
                            return str(_sel_val)
        return None
    # SELECTED_CHAR_KIND('DEFAULT'): the character half of the same family,
    # answered by character-set NAME rather than by precision (F2018
    # 16.9.163) — the argument is a CHARACTER literal, so it is read from the
    # literal text by the one rule in kind_defaults rather than through the
    # integer-argument helpers above.  Same reason as its siblings: the
    # constant must reach the consumer as a rendered value.
    #
    # A constant expression may spell that character-set name through a named
    # constant as well as as a literal — json-fortran writes
    # ``character(len=*), parameter :: kind_name = 'DEFAULT'`` then
    # ``integer, parameter :: CK = selected_char_kind(kind_name)`` — so the
    # argument is read through the HIR's CHARACTER constant channel when it is
    # not a literal.  A literal-only branch left the whole constant unfolded,
    # and a module constant's unfolded fallback emits the call itself, whose
    # name has no C++ symbol (the intrinsic table maps no such runtime
    # function): the generated TU did not compile.
    if name == "SELECTED_CHAR_KIND":
        if expr.args:
            arg = expr.args[0]
            node = arg.expr if isinstance(arg, HirCallArg) else arg
            request = None if node is None else (
                node.value if isinstance(node, HirLiteral)
                else _const_char_value(node, param_values, renames))
            if request is not None:
                from src.kind_defaults import select_char_kind
                k = select_char_kind(request)
                if k is not None:
                    return str(k)
        return None
    # An ISO_FORTRAN_ENV kind ARRAY's element / length — ``LOGICAL_KINDS(3)``,
    # ``SIZE(LOGICAL_KINDS)`` (F2018 16.10.2).  The table entry IS the
    # processor's kind set, so this is a standard fixed value, not an
    # inference — and it is placed BEFORE the runtime table below, which
    # would otherwise render such a reference as a call to a name no
    # translation unit defines.
    _ka = _kind_array_inquiry_value(name, expr, param_values, renames)
    if _ka is not None:
        return str(_ka)
    # A MODEL inquiry is a property of its ARGUMENT's type, so in a constant
    # expression it is a literal (see ``_MODEL_BY_TYPE``) — and rendering it
    # as the runtime call would ask for whatever width the C++ literal
    # happens to have, which is how a single-precision `minexponent(0._wp)`
    # answered for a double.  An argument whose model this fold does not
    # hold keeps the call, as before.
    if name in _MODEL_INQUIRIES:
        _mv = _model_inquiry_value(name, expr, target_cpp_type, flags)
        if _mv is not None:
            return str(_mv)
    # The one-character family (CHAR / ACHAR) is the single intrinsic whose
    # result is a CHARACTER constant this renderer can state.  Its LEN is the
    # table entry ``intrinsics.CHARACTER_RESULT_INTRINSICS`` fixes at compile
    # time (an INTEGER entry, keyed on the FORTRAN name), and as a CONSTANT it
    # has a character's TEXT — the shape a ``//`` operand needs and the shape
    # this renderer's C++ literal is.  Without this branch the table below
    # rendered it as the runtime ``static_cast<char>(...)`` call, which is
    # right for a statement and wrong for a constant: ``'a'//achar(47)``
    # then had a non-constant operand and the whole named constant folded to
    # nothing (the caller kept its loud fallback).
    #
    # A character this fold cannot state — a code outside the default
    # character set — FALLS THROUGH to the table's runtime rendering rather
    # than answering nothing, so such a call keeps the treatment it had.
    from src.intrinsics import CHARACTER_RESULT_INTRINSICS as _CRI
    if _CRI.get(name) == 1:
        folded = _const_char_literal(expr, param_values, renames)
        if folded is not None:
            return folded
    c_name = _intrinsic_runtime_name(name, expr.args, target_cpp_type)
    if c_name is None:
        return None   # no helper, or an unresolved width
    raw_args = []
    from src.cpp_ir.cpp_types import CppArrayType
    from src.intrinsics import INTRINSIC_INIT_LIST_ARGS as _ILA
    _init_pos = _ILA.get(name, ())
    # A TRAILING KIND selector is an OPERAND TO DROP, not a value: the result
    # the runtime helper returns already carries that width (``CMPLX(x, y,
    # kind=8)`` is ``f2c::cmplx_double(x, y)``).  The set and the arity are
    # the standard's own argument lists, declared once in
    _arg_nodes = [a.expr if isinstance(a, HirCallArg) else a
                  for a in expr.args]
    _kind_val = None
    if name == "CMPLX" and len(_arg_nodes) >= 2:
        # CMPLX has no third VALUE operand (F2018 16.9.49), so its last one —
        # written positionally or as KIND= — is the type selector, and the
        # result's width is the CONSTRUCTOR's (``f2c::cmplx_double`` for a
        # kind-8 selector).  Rendering it as a third argument emitted
        # ``cmplx_float(x, y, 8)``, which no such function declares
        # (measured: gap_dg_simplify_eoshift_1's complex PARAMETER).
        from src.hir.const_expr import eval_kind_constant as _ekc
        _last = len(_arg_nodes) - 1
        _named = any(str(n).lower() == "kind"
                     for (n, _j) in (getattr(expr, 'keyword_args', None) or []))
        if _named or len(_arg_nodes) == 3:
            _kind_val = _ekc(_arg_nodes[_last],
                             _dict_scope(param_values, renames),
                             set(), renames)
            if _kind_val is not None:
                _arg_nodes = _arg_nodes[:_last]
        if _kind_val is not None:
            from src.intrinsics import complex_ctor_for_kind as _cfk
            c_name = _cfk(_kind_val)
    # ── The KIND selector of a conversion is a TYPE, not an operand ──
    # ``INT(x, KIND)`` / ``REAL(x, KIND)`` / ``FLOAT(x, KIND)``: rendering the
    # selector as a second operand produced ``static_cast<f2c_i4>(x, 4)`` — a
    # C++ comma expression yielding 4 (measured: gap_dg_boz_9's
    # ``real(int(z'3333', kind=4), kind=4)``).  The one list of conversions
    # this applies to is ``intrinsics.CAST_KIND_INTRINSICS``.
    #
    # ── A BOZ actual is the RESULT's bit pattern ──
    # A BOZ literal constant has no type (F2018 7.4.6): it is a bit string,
    # and as the actual of a REAL/FLOAT/DBLE/SNGL/CMPLX conversion the
    # standard defines the result as those bits interpreted in the result type
    # (16.9.45/.72/.163) — never the integer's arithmetic value.  The bit copy
    # is the runtime's TRANSFER, the same helper the statement path uses.
    from src.intrinsics import (BOZ_CONVERSION_VALUE_ARITY as _BVA,
                                CAST_KIND_INTRINSICS as _CKI)
    _boz_width: Optional[int] = None
    _kndsel: Optional[int] = None
    if name in _CKI or name in _BVA:
        _arity = _BVA.get(name, 1)
        _named_kind = any(
            str(n).lower() == "kind"
            for (n, _j) in (getattr(expr, 'keyword_args', None) or []))
        if name == "CMPLX":
            # The block above already dropped the selector and recorded it.
            _kndsel = _kind_val
        elif _named_kind or len(_arg_nodes) > _arity:
            from src.hir.const_expr import eval_kind_constant as _ekc2
            _kndsel = _ekc2(_arg_nodes[-1],
                          _dict_scope(param_values, renames), set(), renames)
            if _kndsel is not None and name in _CKI:
                from src.abi.names import (int_cast_type_name as _ictn,
                                           real_cast_type_name as _rctn)
                c_name = (_ictn(_kndsel) if name in ("INT", "IFIX", "IDINT")
                          else _rctn(_kndsel))
                _arg_nodes = _arg_nodes[:_arity]
        if name in _BVA:
            from src.intrinsics import BOZ_FIXED_RESULT_WIDTH as _BFW
            _boz_width = _BFW.get(name)
            if _boz_width is None:
                _boz_width = (_kndsel if _kndsel is not None
                              else (getattr(flags, 'real_width', 4) or 4))
            if _boz_width not in (4, 8):
                _boz_width = None      # a width this build has no real type for
    # ── A trailing KIND selector is not an OPERAND here either ──
    # The statement path drops it through this same table
    # (``KIND_SELECTOR_VALUE_ARITY``: the runtime helper's result already
    # carries the selector's width), but the CONSTANT path had no such rule
    # and rendered the selector as a second argument:
    # ``f2c::len_trim<f2c_i4>("aa", 4)`` against a one-operand helper — the
    # CPP_BUILD_FAIL behind gap_dg_len_trim.  F2018 16.9.113 makes KIND an
    # optional selector whose value fixes only the RESULT's kind, so it is
    # exactly the fact the ``{w}`` substitution already reads from the
    # declaration; passing it on states the width twice and, worse, in a form
    # no helper declares.
    #
    # Keyed on the ARITY the standard's own argument lists state, never on
    # the argument's spelling, so a positional and a ``KIND=`` selector are
    # the same fact (the emitter's keyword reordering leaves both in place).
    # CMPLX is excluded: its block above already dropped and recorded its
    # selector, and re-truncating here would discard the width it resolved.
    _arg_nodes = _drop_kind_selector(name, _arg_nodes,
                                    getattr(expr, 'keyword_args', None))
    for _i, inner in enumerate(_arg_nodes):
        # An argument may itself be a call to a default-kind helper
        # (``ISHFT(ISHFT(A,1),-1)``), which needs the same declaration type to
        # resolve its own placeholder — so it is threaded down, not dropped.
        # The derived-type table travels with it for the same reason: a
        # component's value may itself be a structure constructor.
        #
        # CMPLX's operands are REAL, not the COMPLEX the declaration holds:
        # threading the declaration down made each operand render as
        # ``f2c_c8{value, 0.0}``, a complex VALUE where the constructor takes
        # a real part (gap_dg_boz_9's ``cmplx(z'..', 3.049426e-10)``).
        _arg_target = target_cpp_type
        if name == "CMPLX" and _complex_type_name(target_cpp_type):
            from src.cpp_ir.cpp_types import CppFundamentalType as _CFT2
            _cw = 8 if _complex_type_name(target_cpp_type) == "f2c_c16" else 4
            _arg_target = _CFT2(f"f2c_r{_cw}", _cw)
        inner_str = resolve_hir_param_expr(inner, param_values,
                                           _arg_target, struct_types,
                                           renames, flags)
        if inner_str is None:
            return None
        if _boz_width is not None and isinstance(inner, HirLiteral) \
                and getattr(inner, 'boz', False):
            inner_str = (f"{FORTRAN_INTRINSIC_TO_C['TRANSFER']}"
                         f"({inner_str}, f2c_r{_boz_width}())")
        # An ARRAY-VALUED argument outside an initializer-list position is a
        # VALUE.  The fold states an array as the brace list ``{...}`` —
        # correct where the construct supplies the target type (a PARAMETER
        # array's declaration, a shape/control parameter the runtime declares
        # as ``std::initializer_list<int>``,
        # ``intrinsics.INTRINSIC_INIT_LIST_ARGS``), but a braced-init-list is
        # NOT a C++ expression and no parameter can be deduced from one:
        # ``f2c::maxloc<f2c_i4>({1.0, 0.0}, 1)`` had no candidate.  Both
        # spellings of an array value reach here — a constructor
        # (``_resolve_array_constructor``) and a reference to a named ARRAY
        # constant, which ``_param_lookup`` inlines to that same brace list —
        # so the test is the argument's TYPE, read from the typed HIR, not the
        # HIR node class.  This renderer cannot state the container the value
        # needs (the element type and the rank are the typed node's, and
        # lowering is the layer that spells them), so it declines and the
        # caller falls back to ``lower_as_initializer`` — the one authority
        # for a value position.
        if _i not in _init_pos and isinstance(getattr(inner, 'cpp_type', None),
                                              CppArrayType):
            return None
        raw_args.append(inner_str)
    return f"{c_name}({', '.join(raw_args)})"


def _resolve_member_access(expr: HirMemberAccess,
                           param_values: Optional[Dict[str, str]],
                           target_cpp_type: Optional[Any] = None,
                           struct_types: Optional[Dict[str, list]] = None,
                           renames: Optional[Mapping[str, str]] = None,
                           flags: Optional[TypeMappingFlags] = None
                           ) -> Optional[str]:
    """Resolve ``X%c`` in a constant expression to the component's value.

    A component reference is a constant expression exactly when its PART-REF
    is, and the value it denotes is decided by two rules the standard states:

    * F2018 7.5.10.2 — ``T(...)%c`` is the value the CONSTRUCTOR gives
      component *c*: the actual that initializes it, or ``c``'s own declared
      default (R742 ``component-init``) when the constructor does not mention
      it.  ``src/hir/struct_ctor.component_value`` is that binding rule, the
      authority derived types are already bound by, so a component selected
      here and one a constructor emits cannot disagree;
    * F2018 19.3.1 — a named constant's VALUE is its declaration, which is
      why ``X`` naming a PARAMETER is the initializer its declaration states.
      That reduction is ``inline_named_constants``'s (the fold's own rule for
      it), applied by the caller that owns the declaring scope: the
      ``param_values`` table this fold is handed holds each constant's
      RENDERED SCALAR text, and a structure's components are not recoverable
      from it.  So a target that is still a NAME answers ``None`` — the
      caller keeps its loud fallback — rather than a guess parsed out of the
      aggregate's text.

    Every other target shape answers ``None``: an array/pointer part-ref, a
    substring, or any expression whose value is not a constructor this fold
    can bind.
    """
    # ``X%c(i)`` is a reference to an ELEMENT of the component; this fold
    # states one scalar value, not an element list, so it refuses.
    if expr.indices:
        return None
    target = expr.target
    if not isinstance(target, HirFunctionCall):
        return None
    # The table is keyed by the C++ struct name — the same name the definition
    # was registered under — so the lookup goes through the ABI authority, as
    # the structure-constructor branch of ``_resolve_call`` does.
    from src.abi.mangle import derived_type_name
    members = (struct_types or {}).get(
        derived_type_name((target.name or "").lower()))
    if members is None:
        return None
    from src.hir.struct_ctor import component_value
    value = component_value(expr.member, target.args, members,
                            getattr(target, 'keyword_args', None) or [])
    if value is None:
        return None
    # A component that no actual initialized answers its DECLARED default,
    # already rendered as C++ text by the type definition; an initialized one
    # is an HIR expression, folded here like any other constant operand (it
    # may be a nested constructor, so the derived-type table travels with it).
    rendered = value if isinstance(value, str) else resolve_hir_param_expr(
        value, param_values, target_cpp_type, struct_types, renames, flags)
    if rendered is None:
        return None
    # The declaration's storage type is the authority for this constant's
    # form, exactly as for a named REAL constant in a COMPLEX one (the
    # ``HirVariable`` branch above routes through the same helper).
    return _as_complex(rendered, target_cpp_type)


def _first_int_arg(expr: HirFunctionCall, param_values: Optional[Dict[str, str]],
                   renames: Optional[Mapping[str, str]] = None) -> Optional[int]:
    """Resolve the first integer argument of a kind-selection call."""
    return _nth_int_arg(expr, 0, param_values, renames)


def _nth_int_arg(expr: HirFunctionCall, i: int,
                 param_values: Optional[Dict[str, str]],
                 renames: Optional[Mapping[str, str]] = None) -> Optional[int]:
    """Resolve argument *i* of a kind-selection call, when it is an integer."""
    if len(expr.args) <= i:
        return None
    arg = expr.args[i]
    node = arg.expr if isinstance(arg, HirCallArg) else arg
    s = resolve_hir_param_expr(node, param_values, renames=renames)
    if s is None:
        return None
    try:
        return int(float(s))
    except (ValueError, TypeError):
        return None

