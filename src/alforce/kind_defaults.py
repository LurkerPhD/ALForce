"""
Fortran default kind constants — single source of truth (audit 3.9).

The parser folds ``KIND()`` / ``SELECTED_INT_KIND`` / ``SELECTED_REAL_KIND`` /
``SELECTED_CHAR_KIND``
at compile time and therefore needs the Fortran-standard default kind
numbers (Fortran 2008 Table 7.2).  ``src/type_mapping.py`` resolves the
flag-dependent C++ widths for the same default kinds.  The two must stay
consistent whenever a new default kind width is introduced (e.g. ``-i2`` /
``-r16``), so the standard constants live here — a leaf module both layers
can import — instead of being duplicated in the parser.

``kind_to_byte_size`` maps the default-kind number to the i4/r4 byte size;
``type_mapping``'s width logic applies ``-i8``/``-r8`` on top.
"""

import decimal
from decimal import Decimal
from fractions import Fraction
import math
from typing import Dict, Optional, Tuple, Union

KIND_CHARACTER = 1        # default character kind
KIND_INT1 = 1             # one-byte INTEGER (SELECTED_INT_KIND(1..2))
KIND_INT2 = 2             # two-byte INTEGER (SELECTED_INT_KIND(3..4))
KIND_DEFAULT_INT = 4      # default integer kind
KIND_SINGLE_REAL = 4      # default real (single precision) kind
KIND_DOUBLE = 8           # double precision kind

# The sentinel for "the DEFAULT kind for this type", as distinct from a
# specific kind number.  A folded default-kind NUMBER is wrong in any build
# whose flags redefine the default: gfortran's -fdefault-real-8 /
# -fdefault-integer-8 change what KIND(1.e0) and KIND(1) ARE (measured:
# kind(1.e0) is 4 by default and 8 under -fdefault-real-8; kind(1) is 4 and
# 8 under -fdefault-integer-8), so folding them to the standard 4 pins the
# wrong width in exactly the builds that need it most.
# ``type_mapping`` reads this sentinel as "no explicit kind given" and takes
# the width from the flags -- the rule is spelled there as "bare, or an
# explicit kind that IS the default" -- so returning it defers the decision
# to the one layer that knows the build.
KIND_DEFAULT = 0

# SELECTED_INT_KIND(R): returns the kind of the narrowest integer type whose
# decimal exponent RANGE covers R — F2018 16.9.170 asks for "the value of the
# kind type parameter of the INTEGER type with the smallest kind value" that
# supports the request, so the tiers are the TYPES, not the build's defaults.
# Every width below is one the pipeline already represents (``f2c_i1`` /
# ``f2c_i2`` / ``f2c_i4`` / ``f2c_i8``), and the boundaries are gfortran's,
# measured by asking it directly:
#
#     R:      1-2   3-4   5-9   10-18   19+
#     kind:     1     2     4      8      16
#
# Modelling only the 4- and 8-byte tiers made ``SELECTED_INT_KIND(2)`` answer
# 4, i.e. a FOUR-byte integer where the standard and both reference compilers
# say one byte — so a kind parameter spelled that way silently widened, and
# ``SIZE(TRANSFER(t, [0_ik1]))`` divided a 64-byte struct by 4 instead of 1
# (measured: gap_dg_transfer_null_1, 16 where gfortran answers 64).
INT_KIND_1_MAX_RANGE = 2
INT_KIND_2_MAX_RANGE = 4
INT_KIND_4_MAX_RANGE = 9
INT_KIND_8_MAX_RANGE = 18

# SELECTED_REAL_KIND(P): returns kind with at least P decimal digits of precision
REAL_KIND_4_MAX_PREC = 6
REAL_KIND_8_MAX_PREC = 15

# The RANGE half of SELECTED_REAL_KIND (F2018 16.9.161): the decimal exponent
# range each default width provides.  ``SELECTED_REAL_KIND(6, 300)`` asks for
# single PRECISION but an 8-byte RANGE, and gfortran answers 8 — the range
# argument is not decoration.  (SELECTED_INT_KIND has no separate precision:
# its single argument IS the range, so INT_KIND_*_MAX_RANGE above serves both.)
REAL_KIND_4_MAX_EXP = 37
REAL_KIND_8_MAX_EXP = 307


def select_kind_from_precision(name: str, p: int,
                               r: Optional[int] = None) -> Optional[int]:
    """The kind ``SELECTED_REAL_KIND(P[,R])`` / ``SELECTED_INT_KIND(R)`` selects.

    These two inquiries are how a kind parameter is most often SPELLED
    (``sp = SELECTED_REAL_KIND(6)``, ``dp = SELECTED_REAL_KIND(15)``), so
    every layer that folds a kind parameter needs the same answer: the
    narrowest of the default widths that meets the request.  The rule lives
    here, beside the thresholds it reads, so it is not re-spelled per
    consumer.

    *p* is decimal PRECISION and *r* the decimal exponent RANGE; whichever is
    given must fit.  For ``SELECTED_INT_KIND`` the single argument IS the
    range, so a caller passes it as *p* and leaves *r* unset — the thresholds
    are the same numbers.

    Unlike the standard's kind set, this models the four INTEGER widths the
    pipeline represents (1, 2, 4 and 8 bytes) and the two REAL ones.  A
    request beyond the widest saturates there: gfortran would name kind 16
    for a RANGE past 18 (and for REAL, the 80-bit extended kind 10 up to a
    RANGE of 4931) that f2c has no width for.  Saturating is what the
    PARAMETER renderer always did, so no input that folded correctly before
    folds differently now.

    ``None`` only for a name that is neither inquiry.
    """
    n = (name or "").upper()
    # The two tier tables differ in LENGTH, so the annotation has to be the
    # general tuple-of-triples rather than a 2-element tuple: mypy inferred
    # the narrow type from the first branch and rejected the INTEGER table.
    tiers: Tuple[Tuple[int, int, int], ...]
    if n == "SELECTED_REAL_KIND":
        tiers = ((REAL_KIND_4_MAX_PREC, REAL_KIND_4_MAX_EXP, KIND_SINGLE_REAL),
                 (REAL_KIND_8_MAX_PREC, REAL_KIND_8_MAX_EXP, KIND_DOUBLE))
    elif n == "SELECTED_INT_KIND":
        tiers = ((INT_KIND_1_MAX_RANGE, INT_KIND_1_MAX_RANGE, KIND_INT1),
                 (INT_KIND_2_MAX_RANGE, INT_KIND_2_MAX_RANGE, KIND_INT2),
                 (INT_KIND_4_MAX_RANGE, INT_KIND_4_MAX_RANGE, KIND_DEFAULT_INT),
                 (INT_KIND_8_MAX_RANGE, INT_KIND_8_MAX_RANGE, KIND_DOUBLE))
    else:
        return None
    for max_prec, max_range, kind in tiers:
        if p <= max_prec and (r is None or r <= max_range):
            return kind
    return tiers[-1][2]


# ── SELECTED_CHAR_KIND(NAME) ───────────────────────────────────────
# F2018 16.9.163: the argument is a character SET NAME, so the inquiry is
# answered by name rather than by precision.  A name that is no character
# set at all answers the standard's -1, which is unusable as a kind — so a
# kind selector spelled through this call keeps no explicit kind instead of
# taking a wrong width.
#
# The names this table knows are the sets this processor provides, with the
# KIND value gfortran assigns each: DEFAULT / ASCII are the one-byte set
# (kind 1), and ISO 10646 is the four-byte UCS-4 set (kind 4).  The KIND
# value matters even though the emitted C++ character representation is a
# byte string for both: CHARACTER's KIND type parameter selects the
# character SET, so it is part of the type — the two kinds may be the
# specifics that a single generic (an ``INTERFACE OPERATOR(//)`` over both)
# is distinguished by, and a kind selector that folded to "no value" would
# leave that generic's reference unresolved or resolved to the wrong
# specific.
CHAR_KIND_NO_SUCH_SET = -1
CHAR_KIND_UCS4 = 4
_CHAR_SET_NAMES = {
    "DEFAULT": KIND_CHARACTER,      # the processor's default character set
    "ASCII": KIND_CHARACTER,        # == the default set on the targets f2c models
    "ISO_10646": CHAR_KIND_UCS4,    # UCS-4: 4-byte characters
}


def select_char_kind(request: str) -> Optional[int]:
    """The kind ``SELECTED_CHAR_KIND(NAME)`` selects, or ``None`` if *request*
    is not a character literal to select from.

    *request* is the inquiry's argument as the calling layer has it — the
    raw Fortran literal text (``"'DEFAULT'"``, quotes included) or an
    already-unquoted name.  Normalising here keeps the "how is a character
    set name spelled" question in one place: the name is blank-padded in
    Fortran, so surrounding blanks and the literal's quotes are removed
    before the comparison.

    A negative answer (``CHAR_KIND_NO_SUCH_SET``) is the standard's own answer
    for "no such character set", returned to the caller as-is: it is a value
    the program may legitimately compare against, not an error.  ``None`` is
    reserved for an argument this function cannot read at all (an empty
    string), which is a question for the caller's evaluator, not for this
    rule.
    """
    if request is None:
        return None
    text = str(request).strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        text = text[1:-1]
    text = text.strip().upper()
    if not text:
        return None
    return _CHAR_SET_NAMES.get(text, CHAR_KIND_NO_SUCH_SET)


KIND_TO_BYTE_SIZE = {
    KIND_CHARACTER: 1,
    KIND_INT1: 1,
    KIND_INT2: 2,
    KIND_DEFAULT_INT: 4,
    KIND_SINGLE_REAL: 4,
    KIND_DOUBLE: 8,
}


def kind_of_literal(lit_type: str, explicit_kind: int = 0) -> Optional[int]:
    """The kind a LITERAL's own type gives it (F2018 16.9.100).

    ``KIND(1.e0)`` / ``KIND(1)`` / ``KIND(1.d0)`` / ``KIND('a')`` all reduce
    to this, so both evaluators that fold such a call -- the parser's
    ``_eval_param_call`` and the HIR's ``eval_kind_constant`` -- route
    through this one function.  Two implementations is how they came to
    disagree: the parser folded the standard number while the HIR used the
    literal's own kind, and ``REAL(WP)`` resolved differently depending on
    whether ``WP`` was declared locally or USE-imported.

    A literal carrying an EXPLICIT kind keeps it (``1.0_8`` is 8 in every
    build); a literal with the DEFAULT kind returns ``KIND_DEFAULT``, so
    ``-fdefault-real-8`` / ``-fdefault-integer-8`` decide the width.

    Returns ``None`` for a literal that carries no kind at all.
    """
    lt = (lit_type or "").upper()
    if lt in ("DOUBLE", "DOUBLE PRECISION"):
        return KIND_DOUBLE
    if lt in ("REAL", "INTEGER", "COMPLEX"):
        return explicit_kind if explicit_kind else KIND_DEFAULT
    if lt == "CHARACTER":
        return KIND_CHARACTER
    return None


def _integer_model(width: int) -> Dict[str, Union[int, float, Decimal]]:
    """The INTEGER model at *width* bytes: RADIX / DIGITS / RANGE / HUGE."""
    p = 8 * width - 1
    r = 0
    while 10 ** (r + 1) <= 2 ** p - 1:
        r += 1
    return {"RADIX": 2, "DIGITS": p, "RANGE": r, "HUGE": (2 ** p) - 1}


EXTENDED_REAL_CTX = decimal.Context(prec=40, Emax=100000, Emin=-100000)


def fraction_to_extended_real(value: Fraction) -> Decimal:
    """Convert an exact Fraction to a 40-digit extended-range Decimal."""
    return EXTENDED_REAL_CTX.divide(Decimal(value.numerator), Decimal(value.denominator))


def to_extended_real(value: Union[int, float, Decimal, str]) -> Optional[Decimal]:
    """Convert an int, finite float, Decimal, or numeric string to extended Decimal."""
    if isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        res = EXTENDED_REAL_CTX.plus(value)
    elif isinstance(value, int):
        res = EXTENDED_REAL_CTX.create_decimal(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            return None
        res = EXTENDED_REAL_CTX.plus(Decimal.from_float(value))
    elif isinstance(value, str):
        try:
            res = EXTENDED_REAL_CTX.create_decimal(value.strip())
        except decimal.InvalidOperation:
            return None
    else:
        return None
    return res if res.is_finite() else None


def _real_model(
    digits: int,
    precision: int,
    range_: int,
    minexponent: int,
    maxexponent: int,
) -> Dict[str, Union[int, float, Decimal]]:
    """The REAL model at a width: inquiry properties and derived exact values."""
    eps = Fraction(1, 2 ** (digits - 1))
    tiny = Fraction(1, 2 ** (1 - minexponent))
    huge = (1 - Fraction(1, 2 ** digits)) * (2 ** maxexponent)
    model: Dict[str, Union[int, float, Decimal]] = {
        "RADIX": 2,
        "DIGITS": digits,
        "PRECISION": precision,
        "RANGE": range_,
        "MINEXPONENT": minexponent,
        "MAXEXPONENT": maxexponent,
    }
    if maxexponent <= 1024:
        model["EPSILON"] = float(eps)
        model["TINY"] = float(tiny)
        model["HUGE"] = float(huge)
    else:
        model["EPSILON"] = fraction_to_extended_real(eps)
        model["TINY"] = fraction_to_extended_real(tiny)
        model["HUGE"] = fraction_to_extended_real(huge)
    return model


EXTENDED_REAL_MAX: Decimal = fraction_to_extended_real((1 - Fraction(1, 2 ** 113)) * (2 ** 16384))
X87_LDBL_MAX: Decimal = fraction_to_extended_real((1 - Fraction(1, 2 ** 64)) * (2 ** 16384))


_MODEL_BY_TYPE: Dict[str, Dict[str, Union[int, float, Decimal]]] = {
    **{f"f2c_i{w}": _integer_model(w) for w in (1, 2, 4, 8, 16)},
    "f2c_r4": _real_model(digits=24, precision=6, range_=37,
                          minexponent=-125, maxexponent=128),
    "f2c_r8": _real_model(digits=53, precision=15, range_=307,
                          minexponent=-1021, maxexponent=1024),
    "f2c_r16": _real_model(digits=113, precision=33, range_=4931,
                           minexponent=-16381, maxexponent=16384),
}

_MODEL_INQUIRIES = frozenset(
    {"RADIX", "DIGITS", "PRECISION", "RANGE", "MINEXPONENT", "MAXEXPONENT",
     "EPSILON", "TINY", "HUGE"}
)
