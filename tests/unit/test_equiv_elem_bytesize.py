"""EQUIVALENCE element byte size must not silently default to INTEGER.

Round-20 audit finding (group C, finding 5), which the audit demonstrated with
AddressSanitizer as a global-buffer-overflow.

``_elem_byte_size`` derives a variable's byte stride from its resolved C++
type.  Its last resort is ``return 4`` — the width of an INTEGER — and the
CHARACTER arm guarding it read::

    if hasattr(t, 'length') and t.length and t.length > 0:
        return t.length

``CppStringType`` carries its length in ``length``, and the pipeline uses
**-1** as the "assumed length" marker (``CHARACTER(LEN=*)`` dummies and
deferred-length results — ``char_len_resolution`` writes
``CppStringType(length=-1)`` for exactly those).  ``-1`` is truthy but not
``> 0``, so an assumed-length CHARACTER fell straight through to ``4``: every
EQUIVALENCE alias over such a variable got an INTEGER-sized stride but a
1-byte element, so the two views disagree and the alias walks off the buffer.

``0`` (a deferred length whose runtime value is not yet known) and the
``-1`` marker are both "length not statically known", never "4 bytes".
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.cpp_ir.cpp_types import (  # noqa: E402
    CppArrayType, CppFundamentalType, CppNamedType, CppStringType,
)
from src.lowering.equiv_hir import _elem_byte_size  # noqa: E402


def test_assumed_length_character_is_not_four_bytes():
    """``CHARACTER(LEN=*)`` — length marker -1 must not become 4."""
    assert _elem_byte_size(CppStringType(length=-1)) == 1


def test_deferred_length_character_is_not_four_bytes():
    """Length 0 = runtime-resolved, so the only known byte is the 1-byte
    element; a 4-byte stride here is the same overflow."""
    assert _elem_byte_size(CppStringType(length=0)) == 1


def test_array_of_assumed_length_character():
    """The array form walks the element type, so it inherits the same bug."""
    t = CppArrayType(element_type=CppStringType(length=-1), extents=[10])
    assert _elem_byte_size(t) == 1


# ── and the cases the function already got right must not move ──

def test_known_character_length_is_honoured():
    assert _elem_byte_size(CppStringType(length=10)) == 10


def test_fundamental_size_is_honoured():
    assert _elem_byte_size(CppFundamentalType(name="f2c_i4", size=4)) == 4
    assert _elem_byte_size(CppFundamentalType(name="f2c_r8", size=8)) == 8


def test_named_type_size_is_honoured():
    assert _elem_byte_size(CppNamedType(name="pt", size=24)) == 24
