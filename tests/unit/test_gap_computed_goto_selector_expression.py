"""A computed GOTO's selector is an EXPRESSION, not just a name.

F2018 11.1.8.2: the selector of a computed GOTO is a scalar integer
expression.  The parser assumed otherwise::

    # The selector is a variable name or an integer literal
    if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
        selector = Identifier(name=self.advance().value)
        return ComputedGoto(labels=labels, expression=selector)

One token was consumed and the statement returned.  For ``ABS( MODE )`` that
produced ``Identifier(name='ABS')`` and left ``( MODE )`` unconsumed, so the
reference resolved as a VARIABLE named ``abs``:

    error[H007]: unit 'SLATM1' references variable 'abs' which resolves to no
    symbol in the scoped symbol table
    error[H008]: unit 'SLATM1' contains an untyped expression (HirVariable):
    ExprTypeResolutionPass left cpp_type=None
    [FAIL] slatm1.cpp — generator error, no .cpp produced

The LAPACK MATGEN generators all use this shape to pick a code path::

    GO TO ( 10, 30, 50, 70, 90, 110 )ABS( MODE )

because the documentation defines ``MODE < 0`` as ``ABS(MODE)``.  Six files
(``c/d/s/z latm1``, ``d/s latm7``) plus their ``_64`` variants failed for
this one reason.

These tests judge the parsed SELECTOR — the root — so they fail on the real
defect rather than on a downstream symptom.
"""

import pytest

from src.lexer.lexer import FortranLexer
from src.parser.parser import FortranParser


def _parse_body(src):
    """Parse *src* as a fixed-form program and return its statement list."""
    units = FortranParser(
        FortranLexer(src, "t.f", free_format=False).tokenize(), "t.f").parse()
    return units[0].body


def _computed_goto(src):
    for st in _parse_body(src):
        if type(st).__name__ == "ComputedGoto":
            return st
    raise AssertionError("no ComputedGoto parsed from: " + src)


class TestComputedGotoSelector:
    """The selector keeps its full expression form."""

    def test_function_call_selector_is_not_reduced_to_a_name(self):
        """``ABS( MODE )`` is a call, not a variable reference to ``abs``."""
        st = _computed_goto(
            "      PROGRAM P\n"
            "      INTEGER MODE\n"
            "      GO TO ( 10, 30, 50 )ABS( MODE )\n"
            " 10   CONTINUE\n"
            "      END\n")
        sel = st.expression
        assert type(sel).__name__ == "FunctionCall", (
            "the selector was reduced to %r — the LAPACK MATGEN shape"
            % (type(sel).__name__,))
        assert st.labels == [10, 30, 50]

    def test_plain_variable_selector_still_parses(self):
        """A bare name keeps working (the form the parser special-cased)."""
        st = _computed_goto(
            "      PROGRAM P\n"
            "      INTEGER K\n"
            "      GO TO ( 10, 30 )K\n"
            " 10   CONTINUE\n"
            "      END\n")
        assert type(st.expression).__name__ == "Identifier"

    def test_integer_literal_selector_still_parses(self):
        """An integer literal keeps working."""
        st = _computed_goto(
            "      PROGRAM P\n"
            "      GO TO ( 10, 30 )2\n"
            " 10   CONTINUE\n"
            "      END\n")
        assert type(st.expression).__name__ == "Literal"

    def test_arithmetic_selector_parses(self):
        """A general integer expression is legal and must parse."""
        st = _computed_goto(
            "      PROGRAM P\n"
            "      INTEGER MODE\n"
            "      GO TO ( 10, 30, 50 )MOD(MODE,3)+1\n"
            " 10   CONTINUE\n"
            "      END\n")
        assert type(st.expression).__name__ == "BinaryOp"


class TestSelectorStatementBoundary:
    """The selector must consume exactly its own expression.

    The old code returned after ONE token and left ``( MODE )`` in the token
    stream, so the statement boundary was wrong for every following
    statement.  The next statement must start where it should.
    """

    def test_following_statement_is_not_swallowed(self):
        body = _parse_body(
            "      PROGRAM P\n"
            "      INTEGER MODE, N\n"
            "      GO TO ( 10, 30, 50 )ABS( MODE )\n"
            "      N = 7\n"
            " 10   CONTINUE\n"
            "      END\n")
        kinds = [type(s).__name__ for s in body]
        assert "Assignment" in kinds, (
            "the statement after the computed GOTO was lost: " + repr(kinds))

    def test_no_identifier_named_abs_is_introduced(self):
        """Regression guard for the exact symptom: a bare ``abs`` reference.

        The test is on the NODE TYPE: a ``FunctionCall`` also carries
        ``name='ABS'``, so ``getattr(sel, 'name')`` cannot tell the call from
        the corruption.  Only the Identifier form is the defect.
        """
        st = _computed_goto(
            "      PROGRAM P\n"
            "      INTEGER MODE\n"
            "      GO TO ( 10, 30, 50 )ABS( MODE )\n"
            " 10   CONTINUE\n"
            "      END\n")
        sel = st.expression
        assert type(sel).__name__ != "Identifier", (
            "the selector is a bare Identifier named %r — the corruption "
            "is back" % (getattr(sel, "name", ""),))
