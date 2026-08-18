"""Consistency test for the single-source Fortran default-kind constants.

``src/kind_defaults.py`` holds the Fortran-standard default kind numbers the
parser folds at compile time; ``src/type_mapping._SIZE_MAP`` holds the
flag-dependent byte sizes for the same kinds.  The two encode the same
default-width facts (audit 3.9 — drift prevention): a future ``-i2``/``-r16``
change must update both, and this test fails loudly if they disagree.
"""

from src.kind_defaults import (
    KIND_CHARACTER, KIND_DEFAULT_INT, KIND_SINGLE_REAL, KIND_DOUBLE,
    INT_KIND_4_MAX_RANGE, INT_KIND_8_MAX_RANGE,
    REAL_KIND_4_MAX_PREC, REAL_KIND_8_MAX_PREC,
    KIND_TO_BYTE_SIZE,
)
from src.type_mapping import _SIZE_MAP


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
