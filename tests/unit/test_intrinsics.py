"""
Unit tests for ``src/intrinsics.py`` — Fortran intrinsic → C++ runtime table.

Verifies that every intrinsic mapping resolves to a C++ runtime name,
that ``runtime_name()`` is case-insensitive, and that the table has no
duplicate keys or obvious inconsistencies.
"""

import pytest

from src.intrinsics import (
    FORTRAN_INTRINSIC_TO_C,
    INTRINSIC_NAMES,
    runtime_name,
)


# ── runtime_name() ───────────────────────────────────────────────

class TestRuntimeName:
    def test_known_intrinsic(self):
        assert runtime_name("ABS") == "f2c::abs"

    def test_case_insensitive(self):
        assert runtime_name("abs") == "f2c::abs"
        assert runtime_name("Abs") == "f2c::abs"

    def test_known_mapping_std(self):
        assert runtime_name("SQRT") == "std::sqrt"

    def test_unknown_returns_original(self):
        assert runtime_name("FOOBAR") == "FOOBAR"

    def test_unknown_lowercase_returns_original_case(self):
        assert runtime_name("foobar") == "foobar"

    def test_trim_in_names(self):
        assert runtime_name("TRIM") == "f2c::trim"

    def test_runtime_prefixed_function(self):
        assert runtime_name("IABS") == "f2c::abs"

    def test_allocated_mapping(self):
        # ALLOCATED → f2c::allocated (both owning ``arr`` and the
        # native-Fortran descriptor view implement it — audit §3.13).
        assert "ALLOCATED" in FORTRAN_INTRINSIC_TO_C
        assert FORTRAN_INTRINSIC_TO_C["ALLOCATED"] == "f2c::allocated"
        assert runtime_name("ALLOCATED") == "f2c::allocated"
        assert runtime_name("allocated") == "f2c::allocated"


# ── Table consistency ────────────────────────────────────────────

class TestTableConsistency:
    def test_keys_are_uppercase(self):
        for key in FORTRAN_INTRINSIC_TO_C:
            assert key == key.upper(), f"key not uppercase: {key}"

    def test_no_empty_values(self):
        for key, val in FORTRAN_INTRINSIC_TO_C.items():
            assert val.strip(), f"empty value for {key}"

    def test_all_values_reference_runtime_or_std(self):
        for key, val in FORTRAN_INTRINSIC_TO_C.items():
            # Values should be C++ expressions: either f2c::/std:: or a cast
            assert any(pfx in val for pfx in ("f2c::", "std::", "static_cast",
                                               "present_")), f"unusual value for {key}: {val}"

    def test_duplicate_value_aliases(self):
        # Several Fortran intrinsics map to the same runtime function — fine.
        # Just ensure no key maps to itself (infinite recursion in lowering).
        for key, val in FORTRAN_INTRINSIC_TO_C.items():
            assert val.lower() != key.lower(), f"{key} maps to itself"

    def test_intrinsic_names_are_superset_of_keys(self):
        for key in FORTRAN_INTRINSIC_TO_C:
            assert key in INTRINSIC_NAMES, f"{key} missing from INTRINSIC_NAMES"

    def test_inline_intrinsics_in_names(self):
        for name in ("TRIM", "LEN_TRIM", "SCAN", "VERIFY", "REPEAT"):
            assert name in INTRINSIC_NAMES


# ── Specific mappings (spot checks) ─────────────────────────────

class TestSpotChecks:
    def test_trig_functions(self):
        assert FORTRAN_INTRINSIC_TO_C["SIN"] == "std::sin"
        assert FORTRAN_INTRINSIC_TO_C["DSIN"] == "std::sin"
        assert FORTRAN_INTRINSIC_TO_C["COS"] == "std::cos"

    def test_complex_functions(self):
        assert FORTRAN_INTRINSIC_TO_C["CEXP"] == "f2c::cexp"
        assert FORTRAN_INTRINSIC_TO_C["CSQRT"] == "f2c::csqrt"

    def test_min_max_variants(self):
        assert FORTRAN_INTRINSIC_TO_C["MAX"] == "f2c::max_double"
        assert FORTRAN_INTRINSIC_TO_C["MAX0"] == "f2c::max0"
        assert FORTRAN_INTRINSIC_TO_C["MIN0"] == "f2c::min0"

    def test_io_runtime(self):
        assert FORTRAN_INTRINSIC_TO_C["OPEN"] == "f2c::open"
        assert FORTRAN_INTRINSIC_TO_C["WRITE"] == "f2c::write"
        assert FORTRAN_INTRINSIC_TO_C["READ"] == "f2c::read"

    def test_bitwise(self):
        # A bit operation runs at the KIND of its first argument — the
        # DEFAULT integer, so the caller names the width.  Emitted bare, both
        # operands were `int` and ISHFT(1, 31) shifted a 32-bit SIGNED value
        # to -2147483648 where Fortran gives 2147483648.
        assert runtime_name("IAND") == "f2c::bit_iand<f2c_i4>"
        assert runtime_name("IAND", int_width=8) == "f2c::bit_iand<f2c_i8>"
        assert runtime_name("IOR") == "f2c::bit_ior<f2c_i4>"
        assert runtime_name("IEOR") == "f2c::bit_ieor<f2c_i4>"
        # ISHFT/ISHFTC take I's OWN kind (F2018 16.9.96 / 16.9.94), so the
        # width is deduced from the VALUE operand and the name is emitted bare.
        assert runtime_name("ISHFT") == "f2c::ishft"

    def test_array_reduction(self):
        assert FORTRAN_INTRINSIC_TO_C["SUM"] == "f2c::sum"
        assert FORTRAN_INTRINSIC_TO_C["PRODUCT"] == "f2c::product"
        assert FORTRAN_INTRINSIC_TO_C["MAXVAL"] == "f2c::maxval"

    def test_type_conversion(self):
        # A kind-less conversion stores through the file's DEFAULT kind, so
        # the table carries a {w} placeholder the consumer resolves against
        # the file's flags (there is no flag-dependent alias to name).
        assert runtime_name("INT") == "static_cast<f2c_i4>"
        assert runtime_name("INT", int_width=8) == "static_cast<f2c_i8>"
        assert runtime_name("FLOAT") == "static_cast<f2c_r4>"
        assert runtime_name("FLOAT", real_width=8) == "static_cast<f2c_r8>"
        assert FORTRAN_INTRINSIC_TO_C["REAL"] == "f2c::real"

    def test_escape_is_uppercase_forward_consistent(self):
        # 'LEN_TRIM' is both in the mapping and in INTRINSIC_NAMES, and its
        # result kind is the file's default INTEGER — the consumer resolves
        # the {w} placeholder it carries.
        assert runtime_name("len_trim") == "f2c::len_trim<f2c_i4>"
        assert runtime_name("len_trim", int_width=8) == "f2c::len_trim<f2c_i8>"
