"""
Unit tests for the Fortran lexer (``src/lexer/lexer.py``).

Covers every token kind, fixed/free format handling, continuation lines,
labels, comments, Hollerith constants, numeric literal forms, strings,
and the dotted-operator vs identifier ambiguity.
"""

import pytest

from src.lexer.lexer import tokenize, FortranLexer, TokenKind, FORTRAN_KEYWORDS

from conftest import token_kinds, token_values


# ── Token kind helpers ────────────────────────────────────────────

def _kinds(src, **kw):
    return token_kinds(tokenize(src, **kw))


def _values(src, **kw):
    return token_values(tokenize(src, **kw))


# ── Fixed format basics ───────────────────────────────────────────

class TestFixedFormat:
    def test_empty_source_has_eof(self):
        toks = tokenize("")
        assert toks[-1].kind == TokenKind.EOF

    def test_single_identifier(self):
        toks = tokenize("      X")
        assert toks[0].kind == TokenKind.IDENTIFIER
        assert toks[0].value == "X"

    def test_keyword_recognized(self):
        toks = tokenize("      PROGRAM HELLO")
        assert toks[0].kind == TokenKind.KEYWORD
        assert toks[0].value == "PROGRAM"

    def test_uppercasing_of_identifiers_preserved(self):
        toks = tokenize("      xyz")
        assert toks[0].value == "xyz"  # lowercase preserved in fixed format

    def test_line_label_columns_1_5(self):
        toks = tokenize("  100  X=1")
        assert toks[0].kind == TokenKind.LABEL
        assert toks[0].value == "100"

    def test_comment_c_line_skipped(self):
        toks = tokenize("C this is a comment\n      X")
        assert all(t.kind != TokenKind.IDENTIFIER for t in toks[:-1]) is False
        # Only the X identifier and EOL/EOF remain
        kinds = [t.kind.name for t in toks]
        assert kinds == ["IDENTIFIER", "EOL", "EOF"]

    def test_inline_comment_removed(self):
        toks = tokenize("      X = 1   ! comment here")
        assert TokenKind.IDENTIFIER in [t.kind for t in toks]
        # no COMMENT token; the '! comment here' part is dropped
        assert not any(t.value == "comment" for t in toks)

    def test_string_keeps_bang(self):
        toks = tokenize("      WRITE(*,*) 'a!b'")
        vals = [t.value for t in toks]
        assert "'a!b'" in vals

    def test_eol_col_is_72_in_fixed_format(self):
        toks = tokenize("      X")
        eol = [t for t in toks if t.kind == TokenKind.EOL][0]
        assert eol.col == 72

    def test_continuation_line(self):
        # Column 6 contains '+' → continuation marker
        src = "      X = 1\n     +     + 2"
        toks = tokenize(src)
        kinds = [t.kind.name for t in toks]
        # Both lines contribute tokens; single EOL at logical end
        assert kinds.count("EOL") == 1

    def test_empty_line_skipped(self):
        toks = tokenize("\n      X")
        assert TokenKind.IDENTIFIER in [t.kind for t in toks]


# ── Free format basics ────────────────────────────────────────────

class TestFreeFormat:
    def test_leading_whitespace_fine(self):
        toks = tokenize("  X = 1", free_format=True)
        assert toks[0].kind == TokenKind.IDENTIFIER

    def test_free_eol_col_is_1(self):
        toks = tokenize("X = 1", free_format=True)
        eol = [t for t in toks if t.kind == TokenKind.EOL][0]
        assert eol.col == 1

    def test_bang_comment_line(self):
        toks = tokenize("! comment\nX = 1", free_format=True)
        assert TokenKind.IDENTIFIER in [t.kind for t in toks]

    def test_inline_comment_removed_free(self):
        toks = tokenize("X = 1 ! trailing", free_format=True)
        assert not any(t.value == "trailing" for t in toks)

    def test_ampersand_continuation(self):
        src = "X = 1 &\n     + 2"
        toks = tokenize(src, free_format=True)
        vals = [t.value for t in toks]
        assert "+" in vals
        assert "2" in vals

    def test_comment_line_inside_a_continuation_does_not_break_it(self):
        """A whole-line comment carries no tokens: it neither continues a
        logical line nor ends one.

        The `&` before it is still pending and the line after it completes
        the statement, so the whole thing is ONE logical line.  Letting the
        comment fall through to the inline-comment stripper cleaned it to the
        empty string, and the "no trailing &" arm then appended that and
        FLUSHED — truncating the statement (`Expected DELIMITER`).  MYSTRAN
        writes this shape in `Source/LK9/LINK9/LINK9.f90`.
        """
        src = ("IF((A) .OR. (B) .OR.                &\n"
               "   ! (E) .OR.\n"
               "   (WN)) THEN\n")
        toks = tokenize(src, free_format=True)
        # ONE logical line: the EOL belongs to the end of the statement.
        assert token_kinds(toks).count("EOL") == 1
        vals = [t.value for t in toks]
        for tok in ("A", "B", "WN", "IF", "THEN"):
            assert tok in vals, f"{tok} lost from the logical line: {vals}"
        # The comment's own content is gone, not folded into the statement.
        assert "E" not in vals

    def test_comment_line_inside_a_continuation_keeps_a_pending_buffer(self):
        """The same shape with several continuation lines: every fragment
        survives, in order."""
        src = ("X = 1 &\n"
               "  ! a whole-line comment\n"
               "  + 2 &\n"
               "  ! another one\n"
               "  + 3\n")
        toks = tokenize(src, free_format=True)
        assert token_kinds(toks).count("EOL") == 1
        vals = token_values(toks)
        assert vals.index("1") < vals.index("2") < vals.index("3")

    def test_a_sentinel_line_is_a_directive_not_a_comment(self):
        """The comment rule must not swallow `!$omp` (F2018 6.2)."""
        toks = tokenize("!$omp parallel do\nX = 1\n", free_format=True)
        assert "OMP_DIRECTIVE" in token_kinds(toks)
        omp = [t for t in toks if t.kind == TokenKind.OMP_DIRECTIVE][0]
        assert omp.value == "parallel do"

    def test_directive_keeps_its_start_line_when_flushed_by_following_do(self):
        toks = tokenize(
            "program p\ninteger i,n\n!$omp parallel do\ndo i=1,n\nend do\n",
            free_format=True,
        )
        omp = next(t for t in toks if t.kind is TokenKind.OMP_DIRECTIVE)
        do = next(t for t in toks if t.kind is TokenKind.KEYWORD and t.value == "DO")
        assert omp.line == 3
        assert do.line == 4

    def test_a_plain_comment_is_still_a_comment(self):
        toks = tokenize("! nothing\nX = 1\n", free_format=True)
        assert "OMP_DIRECTIVE" not in token_kinds(toks)
        assert token_kinds(toks).count("EOL") == 1


# ── Numbers ───────────────────────────────────────────────────────

class TestNumbers:
    def test_integer(self):
        assert _kinds("123", free_format=True)[0] == "INTEGER_LIT"

    def test_integer_large(self):
        assert _values("2147483647", free_format=True)[0] == "2147483647"

    def test_real_with_dot(self):
        toks = tokenize("X = 1.5", free_format=True)
        assert any(t.kind == TokenKind.REAL_LIT and t.value == "1.5" for t in toks)

    def test_real_with_exp(self):
        toks = tokenize("X = 1.5E3", free_format=True)
        assert any(t.kind == TokenKind.REAL_LIT and t.value == "1.5E3" for t in toks)

    def test_real_exp_neg(self):
        toks = tokenize("X = 1.5E-3", free_format=True)
        assert any(t.kind == TokenKind.REAL_LIT and t.value == "1.5E-3" for t in toks)

    def test_double_precision_d(self):
        toks = tokenize("X = 1.5D0", free_format=True)
        assert any(t.kind == TokenKind.DOUBLE_LIT and t.value == "1.5D0" for t in toks)

    def test_double_d_exp(self):
        toks = tokenize("X = 1.5D-3", free_format=True)
        assert any(t.kind == TokenKind.DOUBLE_LIT for t in toks)

    def test_kind_suffix_underscore(self):
        toks = tokenize("X = 123_8", free_format=True)
        assert any(t.kind == TokenKind.INTEGER_LIT and t.value == "123_8" for t in toks)

    def test_kind_suffix_named(self):
        toks = tokenize("X = 123_int32", free_format=True)
        assert any(t.kind == TokenKind.INTEGER_LIT and t.value == "123_int32" for t in toks)

    def test_hex_prefix(self):
        toks = tokenize('X = Z"FF"', free_format=True)
        assert any(t.kind == TokenKind.HEX_LIT for t in toks)

    def test_octal_prefix(self):
        toks = tokenize('X = O"77"', free_format=True)
        assert any(t.kind == TokenKind.OCTAL_LIT for t in toks)

    def test_binary_prefix(self):
        toks = tokenize('X = B"101"', free_format=True)
        assert any(t.kind == TokenKind.BINARY_LIT for t in toks)

    def test_string_hex_suffix(self):
        toks = tokenize("X = 'FF'X", free_format=True)
        assert any(t.kind == TokenKind.HEX_LIT for t in toks)

    def test_number_in_fixed_statement(self):
        toks = tokenize("      X = 42")
        kinds = [t.kind for t in toks]
        assert TokenKind.INTEGER_LIT in kinds


# ── Strings ───────────────────────────────────────────────────────

class TestStrings:
    def test_single_quoted(self):
        toks = tokenize('X = \'hello\'', free_format=True)
        assert any(t.kind == TokenKind.STRING_LIT and t.value == "'hello'" for t in toks)

    def test_double_quoted(self):
        toks = tokenize('X = "hello"', free_format=True)
        assert any(t.kind == TokenKind.STRING_LIT and t.value == '"hello"' for t in toks)

    def test_escaped_quote(self):
        toks = tokenize("X = 'it''s'", free_format=True)
        assert any(t.kind == TokenKind.STRING_LIT and t.value == "'it''s'" for t in toks)


# ── Hollerith ─────────────────────────────────────────────────────

class TestHollerith:
    def test_hollerith_constant(self):
        toks = tokenize("X = 4HHELL", free_format=True)
        assert any(t.kind == TokenKind.HOLLERITH and t.value == "4HHELL" for t in toks)

    def test_hollerith_value(self):
        toks = tokenize("X = 5HHELLO", free_format=True)
        assert any(t.kind == TokenKind.HOLLERITH and t.value == "5HHELLO" for t in toks)


# ── Operators ─────────────────────────────────────────────────────

class TestOperators:
    def test_dotted_and(self):
        toks = tokenize("A .AND. B", free_format=True)
        assert any(t.kind == TokenKind.OPERATOR and t.value == ".AND." for t in toks)

    def test_dotted_eq(self):
        toks = tokenize("A .EQ. B", free_format=True)
        assert any(t.kind == TokenKind.OPERATOR and t.value == ".EQ." for t in toks)

    def test_dotted_true(self):
        toks = tokenize("X = .TRUE.", free_format=True)
        assert any(t.kind == TokenKind.OPERATOR and t.value == ".TRUE." for t in toks)

    def test_dotted_op_with_spaces(self):
        toks = tokenize("A . AND . B", free_format=True)
        assert any(t.kind == TokenKind.OPERATOR and t.value == ".AND." for t in toks)

    def test_pow(self):
        toks = tokenize("X = A**2", free_format=True)
        assert any(t.kind == TokenKind.OPERATOR and t.value == "**" for t in toks)

    def test_concat(self):
        toks = tokenize("X = A // B", free_format=True)
        assert any(t.kind == TokenKind.OPERATOR and t.value == "//" for t in toks)

    def test_not_eq(self):
        toks = tokenize("IF (A /= B)", free_format=True)
        assert any(t.kind == TokenKind.OPERATOR and t.value == "/=" for t in toks)

    def test_le(self):
        toks = tokenize("IF (A <= B)", free_format=True)
        assert any(t.kind == TokenKind.OPERATOR and t.value == "<=" for t in toks)

    def test_ge(self):
        toks = tokenize("IF (A >= B)", free_format=True)
        assert any(t.kind == TokenKind.OPERATOR and t.value == ">=" for t in toks)

    def test_eq(self):
        toks = tokenize("IF (A == B)", free_format=True)
        assert any(t.kind == TokenKind.OPERATOR and t.value == "==" for t in toks)

    def test_single_operators(self):
        toks = tokenize("X = -A + B * C / D", free_format=True)
        ops = [t.value for t in toks if t.kind == TokenKind.OPERATOR]
        assert "-" in ops and "+" in ops and "*" in ops and "/" in ops


# ── Delimiters ────────────────────────────────────────────────────

class TestDelimiters:
    def test_array_constructor_start(self):
        toks = tokenize("X = (/ 1, 2 /)", free_format=True)
        assert any(t.kind == TokenKind.DELIMITER and t.value == "(/" for t in toks)
        assert any(t.kind == TokenKind.DELIMITER and t.value == "/)" for t in toks)

    def test_parens_commas(self):
        toks = tokenize("CALL F(A, B)", free_format=True)
        dvals = [t.value for t in toks if t.kind == TokenKind.DELIMITER]
        assert "(" in dvals and ")" in dvals and "," in dvals

    def test_colon(self):
        toks = tokenize("A(1:2) = 0", free_format=True)
        assert any(t.kind == TokenKind.DELIMITER and t.value == ":" for t in toks)

    def test_member_dot(self):
        toks = tokenize("P.X = 1", free_format=True)
        assert any(t.kind == TokenKind.DELIMITER and t.value == "." for t in toks)

    def test_semicolon(self):
        toks = tokenize("X = 1; Y = 2", free_format=True)
        assert any(t.kind == TokenKind.DELIMITER and t.value == ";" for t in toks)


# ── Keywords ──────────────────────────────────────────────────────

class TestKeywords:
    def test_all_keywords_lowercase_to_upper(self):
        for kw in FORTRAN_KEYWORDS:
            toks = tokenize(kw, free_format=True)
            assert toks[0].kind == TokenKind.KEYWORD, f"{kw} not keyword"
            assert toks[0].value == kw, f"{kw} value mismatch"

    def test_mixed_case_keyword(self):
        toks = tokenize("  ProGrAm", free_format=True)
        assert toks[0].kind == TokenKind.KEYWORD
        assert toks[0].value == "PROGRAM"

    def test_keyword_followed_by_ident(self):
        toks = tokenize("INTEGER X", free_format=True)
        kinds = [t.kind.name for t in toks]
        assert kinds[:2] == ["KEYWORD", "IDENTIFIER"]


# ── Keyword/identifier split (fixed format artifacts) ────────────

class TestKeywordSplit:
    def test_do_digits_split(self):
        toks = tokenize("DO150I = 1, 10", free_format=True)
        # Should split into DO + label 150 + I
        vals = [t.value for t in toks if t.kind != TokenKind.EOL]
        assert "DO" in vals
        assert any(t.kind == TokenKind.INTEGER_LIT and t.value == "150" for t in toks)

    def test_keyword_plus_ident_no_space(self):
        # A fixed-format continuation rejoins 'DIMENSION' + 'NUMS(2)'
        # into DIMENSIONNUMS(2).  The lexer keeps it ONE identifier —
        # Fortran has no reserved words, so keyword-vs-identifier
        # disambiguation (a continued DIMENSION declaration here) is a
        # parser-level decision via the bare-reference backtrace.
        toks = tokenize("DIMENSIONNUMS(2)", free_format=True)
        kinds = [t.kind.name for t in toks]
        assert kinds[0] == "IDENTIFIER"
        assert toks[0].value == "DIMENSIONNUMS"

    def test_underscore_ident_not_split(self):
        toks = tokenize("X = dot_product(A, B)", free_format=True)
        assert any(t.kind == TokenKind.IDENTIFIER and t.value == "dot_product" for t in toks)

    def test_operator_keyword_prefix_not_split(self):
        # 'equal' should NOT split into EQ + UAL
        toks = tokenize("X = equal", free_format=True)
        assert any(t.kind == TokenKind.IDENTIFIER and t.value == "equal" for t in toks)

    def test_entry_not_split(self):
        # 'entrys' should not become ENTRY + S
        toks = tokenize("entrys = 1", free_format=True)
        assert any(t.kind == TokenKind.IDENTIFIER and t.value == "entrys" for t in toks)


# ── Lexer object API ──────────────────────────────────────────────

class TestLexerAPI:
    def test_tokenize_returns_list(self):
        lexer = FortranLexer("      X", source_file="test.f", free_format=False)
        toks = lexer.tokenize()
        assert isinstance(toks, list)
        assert all(t.source_file == "test.f" for t in toks)

    def test_source_file_attached(self):
        toks = tokenize("      X", source_file="foo.f")
        assert all(t.source_file == "foo.f" for t in toks)

    def test_line_numbers(self):
        toks = tokenize("      X = 1\n      Y = 2", source_file="f")
        idents = [t for t in toks if t.kind == TokenKind.IDENTIFIER]
        assert idents[0].line == 1
        assert idents[1].line == 2

    def test_find_keyword_split_returns_zero_for_short(self):
        assert FortranLexer._find_keyword_split("IFX") == 0

    def test_find_keyword_split_do_digits(self):
        assert FortranLexer._find_keyword_split("DO150") == 2
