"""Unit tests for the PARAMETER-reference fold applied to file-scope text.

A file-scope object's initializer and shape are evaluated outside any program
unit, so neither may NAME a unit-scoped PARAMETER — Fortran folds the
constant to its VALUE there (`DATA R /P/`, `COMMON /C/ A(N)`, `REAL B(N-1)`).

The fold operates on RENDERED C++ text, so it must be blind to anything that
is not code: a substitution inside a string literal corrupts program data.
Regression: MYSTRAN's `WRITE(...,'...TYPE BUSH')` came out as
`...TYPE BU(0.0)H` because `S` is also a PARAMETER name in that program.
"""

import pytest

from src.passes.lower_to_cppir import _fold_param_refs


PV = {'s': '0.0', 'n': '6', 'k': '3', 'alpha': '2.5E0'}


class TestFoldParamRefs:
    def test_folds_a_bare_identifier(self):
        assert _fold_param_refs("n", PV) == "(6)"

    def test_folds_inside_an_expression(self):
        assert _fold_param_refs("n - 1", PV) == "(6) - 1"

    def test_wraps_the_value_to_keep_precedence(self):
        # `-A + B` with A folded to a negative constant must not re-associate.
        assert _fold_param_refs("x + k", {'k': '-1'}) == "x + (-1)"

    def test_leaves_a_longer_identifier_alone(self):
        # A word-boundary match: `n` must not rewrite `ncols`.
        assert _fold_param_refs("ncols", PV) == "ncols"

    def test_leaves_an_unknown_identifier_alone(self):
        assert _fold_param_refs("other", PV) == "other"

    # ── The regression this module exists for ──

    def test_does_not_touch_a_double_quoted_string_literal(self):
        assert _fold_param_refs('"TYPE BUSH"', PV) == '"TYPE BUSH"'

    def test_does_not_touch_a_single_quoted_string_literal(self):
        assert _fold_param_refs("'TYPE BUSH'", PV) == "'TYPE BUSH'"

    def test_does_not_touch_a_letter_separated_literal(self):
        # The MYSTRAN form: letters separated by spaces, so `S` IS a whole
        # word and a naive word-boundary substitution rewrites it —
        #   Got:      ...T Y P E   B U (0.0) H
        #   Expected: ...T Y P E   B U S H
        assert _fold_param_refs('"B U S H"', PV) == '"B U S H"'

    def test_folds_code_but_not_a_literal_in_the_same_text(self):
        assert _fold_param_refs('f2c::write(6), "BUSH", k', PV) \
            == 'f2c::write(6), "BUSH", (3)'

    def test_does_not_touch_an_escaped_quote_inside_a_literal(self):
        assert _fold_param_refs(r'"a\"b s"', PV) == r'"a\"b s"'

    def test_does_not_touch_a_comment(self):
        assert _fold_param_refs("k; // uses s here", PV) == "(3); // uses s here"

    def test_handles_a_literal_containing_the_other_quote_kind(self):
        assert _fold_param_refs("'say \"n\" now'", PV) == "'say \"n\" now'"
