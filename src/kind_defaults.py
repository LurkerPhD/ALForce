"""
Fortran default kind constants — single source of truth (audit 3.9).

The parser folds ``KIND()`` / ``SELECTED_INT_KIND`` / ``SELECTED_REAL_KIND``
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

# SELECTED_INT_KIND(P): returns kind such that -10^P < n < 10^P
INT_KIND_4_MAX_RANGE = 9
INT_KIND_8_MAX_RANGE = 18

# SELECTED_REAL_KIND(P): returns kind with at least P decimal digits of precision
REAL_KIND_4_MAX_PREC = 6
REAL_KIND_8_MAX_PREC = 15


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
