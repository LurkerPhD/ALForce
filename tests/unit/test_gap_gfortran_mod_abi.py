"""Unit tests for gfortran .mod stub ABI fidelity (audit R1 & R2)."""

from __future__ import annotations

import pytest

from alforce.abi import gfortran_mod as g


def test_explicit_variable_bound_dummy_never_becomes_assumed_shape() -> None:
    """R1: EXPLICIT variable-bound dummy must stay raw-pointer ABI, not dimension(:)."""
    spec = [1, 0, "EXPLICIT", [], ["VARIABLE", [], 0, "n"]]
    assert g._format_array_spec(spec, is_dummy=True) == "dimension(*)"
    assert g._format_array_spec([1, 0, "ASSUMED_SHAPE", [], []], is_dummy=True) == "dimension(:)"
    assert g._format_array_spec([2, 0, "ASSUMED_SIZE", [], [], [], []], is_dummy=True) == "dimension(:,*)"
    assert g._format_array_spec([1, 0, "EXPLICIT", ["CONSTANT", ["INTEGER", 4], 0, "1"], ["CONSTANT", ["INTEGER", 4], 0, "5"]], is_dummy=True) == "dimension(5)"


def test_unknown_array_spec_tag_fails_loudly() -> None:
    """R1: Unknown array-spec tag must raise instead of defaulting to dimension(:)."""
    with pytest.raises(ValueError, match="array spec"):
        g._format_array_spec([1, 0, "BAD", [], []], is_dummy=True)


def test_non_final_non_constant_explicit_dummy_bound_fails_loudly() -> None:
    """R1: Only the last dimension can use '*' in Fortran assumed-size syntax."""
    spec = [
        2, 0, "EXPLICIT",
        [], ["VARIABLE", [], 0, "n"],
        [], ["VARIABLE", [], 0, "m"],
    ]
    with pytest.raises(ValueError, match="non-constant"):
        g._format_array_spec(spec, is_dummy=True)


def test_missing_formal_argument_symbol_fails_loudly() -> None:
    """R2: Missing formal argument symbol ID must not fabricate 'integer :: arg_<id>'."""
    sym = g._ModSymbol(
        1,
        "sub",
        "m",
        1,
        ["PROCEDURE", "SUBROUTINE"],
        [],
        [],
        [],
        (42,),
        [],
    )
    with pytest.raises(ValueError, match="arg|formal|42"):
        g._format_procedure_stub(sym, {})
