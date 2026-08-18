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

KIND_CHARACTER = 1        # default character kind
KIND_DEFAULT_INT = 4      # default integer kind
KIND_SINGLE_REAL = 4      # default real (single precision) kind
KIND_DOUBLE = 8           # double precision kind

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
