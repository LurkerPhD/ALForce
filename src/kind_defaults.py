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

from typing import Optional

KIND_CHARACTER = 1        # default character kind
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

# SELECTED_INT_KIND(R): returns kind such that -10^R < n < 10^R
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

    Unlike the standard's kind set, this models only the two default widths
    the pipeline represents (4 and 8 bytes).  A request beyond the wider one
    saturates there; gfortran would name a larger kind (16 for REAL/INTEGER,
    or the 80-bit extended kind 10 for a RANGE up to 4931) that f2c has no
    width for.  Saturating is what the PARAMETER renderer always did, so no
    input that folded correctly before folds differently now.

    ``None`` only for a name that is neither inquiry.
    """
    n = (name or "").upper()
    if n == "SELECTED_REAL_KIND":
        tiers = ((REAL_KIND_4_MAX_PREC, REAL_KIND_4_MAX_EXP, KIND_SINGLE_REAL),
                 (REAL_KIND_8_MAX_PREC, REAL_KIND_8_MAX_EXP, KIND_DOUBLE))
    elif n == "SELECTED_INT_KIND":
        tiers = ((INT_KIND_4_MAX_RANGE, INT_KIND_4_MAX_RANGE, KIND_DEFAULT_INT),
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
