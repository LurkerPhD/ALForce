"""Consistency test for the single-source Fortran default-kind constants.

``src/kind_defaults.py`` holds the Fortran-standard default kind numbers the
parser folds at compile time; ``src/type_mapping._SIZE_MAP`` holds the
flag-dependent byte sizes for the same kinds.  The two encode the same
default-width facts (audit 3.9 — drift prevention): a future ``-i2``/``-r16``
change must update both, and this test fails loudly if they disagree.
"""

import pytest

from alforce.kind_defaults import (
    KIND_CHARACTER, KIND_DEFAULT_INT, KIND_SINGLE_REAL, KIND_DOUBLE,
    KIND_DEFAULT, kind_of_literal,
    INT_KIND_4_MAX_RANGE, INT_KIND_8_MAX_RANGE,
    REAL_KIND_4_MAX_PREC, REAL_KIND_8_MAX_PREC,
    KIND_TO_BYTE_SIZE, select_char_kind, select_kind_from_precision,
)
from alforce.type_mapping import _SIZE_MAP


def test_default_kind_numbers():
    assert KIND_CHARACTER == 1
    assert KIND_DEFAULT_INT == 4
    assert KIND_SINGLE_REAL == 4
    assert KIND_DOUBLE == 8
    # SELECTED_INT_KIND / SELECTED_REAL_KIND range tables.
    assert INT_KIND_4_MAX_RANGE == 9
    assert INT_KIND_8_MAX_RANGE == 18
    assert REAL_KIND_4_MAX_PREC == 6
    assert REAL_KIND_8_MAX_PREC == 15


def test_kind_byte_sizes_match_type_mapping():
    # The parser's default-kind numbers and type_mapping's byte-size map
    # describe the same default widths — they must never drift apart.
    assert KIND_TO_BYTE_SIZE[KIND_CHARACTER] == _SIZE_MAP["CHARACTER"]
    assert KIND_TO_BYTE_SIZE[KIND_DEFAULT_INT] == _SIZE_MAP["INTEGER"]
    assert KIND_TO_BYTE_SIZE[KIND_SINGLE_REAL] == _SIZE_MAP["REAL"]
    assert KIND_TO_BYTE_SIZE[KIND_DOUBLE] == _SIZE_MAP["DOUBLE PRECISION"]


def test_kind_of_literal_defers_the_default_kind():
    """A literal carrying the DEFAULT kind must not fold to a kind NUMBER.

    ``KIND(1.e0)`` is the shape this exists for.  The build flags redefine
    what "the default" is -- gfortran's ``-fdefault-real-8`` /
    ``-fdefault-integer-8`` change ``kind(1.e0)`` from 4 to 8 and
    ``kind(1)`` from 4 to 8 (measured on gfortran 13.3) -- so folding it to
    the standard 4 pins the wrong width exactly in the build that needs the
    wider one.

    The failure that motivated it: ``INTEGER, PARAMETER :: WP = KIND(1.E0)``
    with ``REAL(WP), PARAMETER :: SAFMIN = ...`` (LAPACK's
    la_constants.f90/slamch shape) came out as ``static f2c_r4 safmin`` in
    the 8-byte build.  1.1754944e-38 fits in an r4 so the 4-byte build was
    right BY COINCIDENCE, while 2.2250738585072014e-308 underflowed to 0 in
    the 8-byte one.  Kind 0 means "default", and type_mapping takes the
    width from the flags for it.

    An EXPLICIT kind is a statement about the program, not about the build,
    so it is returned as written -- ``1.0_8`` is 8 in every configuration.
    """
    assert KIND_DEFAULT == 0
    # Default kind -> the sentinel, NOT the standard number.
    assert kind_of_literal("REAL") == KIND_DEFAULT
    assert kind_of_literal("INTEGER") == KIND_DEFAULT
    assert kind_of_literal("REAL", 0) == KIND_DEFAULT
    # An explicit kind travels through unchanged.
    assert kind_of_literal("REAL", 8) == 8
    assert kind_of_literal("INTEGER", 8) == 8
    # DOUBLE PRECISION is a kind, not a default: 8 in every configuration.
    assert kind_of_literal("DOUBLE") == KIND_DOUBLE
    assert kind_of_literal("DOUBLE PRECISION") == KIND_DOUBLE
    assert kind_of_literal("CHARACTER") == KIND_CHARACTER
    # No kind to report.
    assert kind_of_literal("LOGICAL") is None
    assert kind_of_literal("") is None


def test_type_mapping_reads_the_sentinel_as_the_flag_default():
    """The sentinel is only correct because type_mapping consumes it so.

    Stated as an assertion because the two halves are in different modules:
    if type_mapping ever stopped treating kind 0 as "take the flags", the
    sentinel would silently become "4 bytes" and the defect would return
    without either function changing its own contract.
    """
    from alforce.ast_nodes import FortranType
    from alforce.type_mapping import fortran_to_cpp_type, TypeMappingFlags

    for int_width, real_width, want_i, want_r in (
            (4, 4, "f2c_i4", "f2c_r4"),
            (8, 8, "f2c_i8", "f2c_r8")):
        flags = TypeMappingFlags(int_width=int_width, real_width=real_width,
                                 compiler="gfortran")
        default_int = FortranType.from_decl("INTEGER", KIND_DEFAULT, 0)
        default_real = FortranType.from_decl("REAL", KIND_DEFAULT, 0)
        assert fortran_to_cpp_type(default_int, flags).name == want_i
        assert fortran_to_cpp_type(default_real, flags).name == want_r
        # And an explicit kind is NOT dragged along by the flags.
        explicit = FortranType.from_decl("REAL", 4, 0)
        assert fortran_to_cpp_type(explicit, flags).name == "f2c_r4"


@pytest.mark.parametrize(("requested_range", "expected"), [
    (2, 1), (3, 2), (4, 2), (5, 4), (9, 4), (10, 8), (18, 8), (19, 8),
])
def test_integer_kind_selects_the_narrowest_supported_range(requested_range, expected):
    assert select_kind_from_precision("selected_int_kind", requested_range) == expected


@pytest.mark.parametrize(("precision", "exponent_range", "expected"), [
    (6, None, 4), (7, None, 8), (6, 37, 4), (6, 38, 8), (15, 307, 8), (16, 308, 8),
])
def test_real_kind_considers_precision_and_range(precision, exponent_range, expected):
    assert select_kind_from_precision("selected_real_kind", precision, exponent_range) == expected


def test_precision_selection_defers_unknown_inquiry():
    assert select_kind_from_precision("kind", 4) is None


@pytest.mark.parametrize(("request_text", "expected"), [
    ("DEFAULT", 1), ("'ascii   '", 1), (' "iso_10646" ', 4),
    ("unknown", -1), ("'ASCII\"", -1), ("x", -1), ("''", None), (None, None),
])
def test_character_kind_normalizes_literals_and_distinguishes_empty_from_unrecognized(
    request_text, expected,
):
    assert select_char_kind(request_text) == expected
