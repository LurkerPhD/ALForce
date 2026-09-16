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


class TestConstantValueChannel:
    """The fold's VALUE channel: what a constant equals, not what it renders to.

    ``_resolve_binary`` used to answer "what does this operand equal" by
    parsing "what does this operand render to" — ``int(lv)`` on rendered text
    — which works only while the two coincide.  An operand that renders as a
    CALL (``f2c::model_minexponent(0.)``) made every operator above it
    unresolvable, so the initializer rendered empty and the whole PARAMETER
    was dropped (half of LAPACK's BLAS).  ``_value_of`` is the separate
    channel, and these pin the cases where a value must NOT be read off the
    text.
    """

    def test_an_integer_kind_suffix_is_not_part_of_the_value(self):
        # ``2_8`` is the integer 2 with kind 8, so ``2_8 + 1`` is 3.  Read as
        # text it parses as 28, folding the expression to 29 — a silently
        # wrong constant, which is worse than the unresolved one the
        # text-parsing fold used to return here.
        from src.param_expr import resolve_hir_param_expr
        from src.hir.nodes import HirLiteral, HirBinaryOp
        two_8 = HirLiteral(lit_type='INTEGER', value='2_8')
        one = HirLiteral(lit_type='INTEGER', value='1')
        assert resolve_hir_param_expr(HirBinaryOp(op='+', left=two_8,
                                                  right=one)) == '3'

    def test_a_real_kind_suffix_is_not_part_of_the_value(self):
        from src.param_expr import resolve_hir_param_expr
        from src.hir.nodes import HirLiteral, HirBinaryOp
        half = HirLiteral(lit_type='REAL', value='0.5_8')
        one = HirLiteral(lit_type='INTEGER', value='1')
        assert resolve_hir_param_expr(HirBinaryOp(op='*', left=half,
                                                  right=one)) == '0.5'

    def test_a_not_operator_does_not_fold_to_its_operand(self):
        # `.NOT.` shares the unary node with the sign operators, and its
        # result is a logical — answering the operand's value would be
        # silently wrong rather than merely unresolved.
        from src.param_expr import resolve_hir_param_expr
        from src.hir.nodes import HirLiteral, HirUnaryOp
        one = HirLiteral(lit_type='INTEGER', value='1')
        assert resolve_hir_param_expr(
            HirUnaryOp(op='.NOT.', operand=one)) is None

    def test_an_exact_negative_integer_power_is_left_unresolved(self):
        # INTEGER ** negative INTEGER is integer arithmetic whose value this
        # fold does not model; it must stay unresolved rather than answer the
        # float the source never asked for.
        from src.param_expr import resolve_hir_param_expr
        from src.hir.nodes import HirLiteral, HirBinaryOp
        two = HirLiteral(lit_type='INTEGER', value='2')
        minus_one = HirLiteral(lit_type='INTEGER', value='-1')
        assert resolve_hir_param_expr(
            HirBinaryOp(op='**', left=two, right=minus_one)) is None
