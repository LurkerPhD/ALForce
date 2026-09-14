"""
Unit tests for the Fortran literal KIND-suffix authority (audit round 18 F-4).

A literal KIND suffix is spelled either as a digit string naming the byte
width (``1.5_8``, ``1.5E0_8``, ``2_8`` — F2018 7.1.5.1) or as a named KIND
(``1.5_r8``, ``1.5D0``).  Two renderers each stripped only the named form
with their own copy of ``_[a-zA-Z_]\\w*$``, so a digit suffix leaked into
the emitted C++ literal as an invalid user-defined suffix (``1.5E0_8f``,
``2.5_8``) — a build failure the pipeline still reported as success.

``type_mapping.split_literal_kind_suffix`` is the single authority; these
tests pin its contract and the behaviour of both consumers.
"""

import pytest

from src.type_mapping import split_literal_kind_suffix
from src.param_expr import literal_to_cpp
from src.lowering.expr_hir import _lower_literal
from src.hir.nodes import HirLiteral


# ── The authority ───────────────────────────────────────────────

@pytest.mark.parametrize("text,stripped,kind", [
    # digit suffix — the width it names is returned
    ("1.5_8", "1.5", 8),
    ("1.5_4", "1.5", 4),
    ("1.5_16", "1.5", 16),
    ("1.5E0_8", "1.5E0", 8),
    ("1.5d0_8", "1.5d0", 8),
    ("2_8", "2", 8),
    ("-1.5_8", "-1.5", 8),
    # named suffix — stripped, no width claimed (the parser folds the
    # named KIND into the literal's lit_type before lowering sees it)
    ("1.5_r8", "1.5", 0),
    ("1.5_dp", "1.5", 0),
    ("1.5D0", "1.5D0", 0),
    ("1.5e-10", "1.5e-10", 0),
    # no suffix at all
    ("1.5", "1.5", 0),
    ("1", "1", 0),
    ("", "", 0),
])
def test_split_literal_kind_suffix(text, stripped, kind):
    assert split_literal_kind_suffix(text) == (stripped, kind)


def test_named_suffix_does_not_look_like_a_digit_suffix():
    """``1.5_r8`` must not report width 0 as if it were a digit width."""
    assert split_literal_kind_suffix("1.5_r8")[1] == 0
    assert split_literal_kind_suffix("1.5_8")[1] == 8


# ── Consumer: the PARAMETER literal renderer ────────────────────

@pytest.mark.parametrize("value,expected", [
    ("2.5_8", "2.5"),
    ("1.5E0_8", "1.5E0"),
    ("1.5_4", "1.5"),
    ("2.5_r8", "2.5"),
    ("1.5D0", "1.5D0"),
])
def test_param_literal_renderer_strips_kind_suffix(value, expected):
    assert literal_to_cpp("REAL", value) == expected


# ── Consumer: HIR literal lowering ──────────────────────────────

class _Ctx:
    """Minimal LowerContext stand-in: only ``real_width`` is consulted."""

    def __init__(self, real_width):
        self.real_width = real_width


def _real_literal(value):
    return HirLiteral(value=value, lit_type="REAL")


@pytest.mark.parametrize("value,expected", [
    # an explicit 4-byte kind is a C++ float literal
    ("1.5_4", "1.5f"),
    # a wider kind is not: it must not be narrowed to float by -r4
    ("1.5_8", "1.5"),
    ("1.5E0_8", "1.5E0"),
    ("1.5_16", "1.5"),
    # a named suffix claims no width — the historical default-width rule
    # applies (float under -r4, double under -r8)
    ("1.5_r8", "1.5f"),
    ("1.5E0", "1.5E0f"),
])
def test_hir_literal_lowering_real_width_4(value, expected):
    lit = _lower_literal(_real_literal(value), _Ctx(real_width=4))
    assert lit.value == expected
    assert "_" not in lit.value


@pytest.mark.parametrize("value,expected", [
    # under -r8 the default-kind literal is already double; the explicit
    # 4-byte kind must still be a float literal
    ("1.5_4", "1.5f"),
    ("1.5_8", "1.5"),
    ("1.5", "1.5"),
    ("1.5_r8", "1.5"),
])
def test_hir_literal_lowering_real_width_8(value, expected):
    lit = _lower_literal(_real_literal(value), _Ctx(real_width=8))
    assert lit.value == expected
    assert "_" not in lit.value


def test_double_literal_lit_type_is_preserved():
    """A DOUBLE literal never takes the float suffix and keeps its lit_type
    (the ABI wrapper sizes its temporary from it)."""
    lit = _lower_literal(HirLiteral(value="1.5E0", lit_type="DOUBLE"),
                         _Ctx(real_width=4))
    assert lit.value == "1.5E0"
    assert lit.lit_type == "DOUBLE"
