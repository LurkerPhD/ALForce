"""OpenFAST EDD quartic (modules/nwtc-library/src/Polynomial/quartic.f90), parse failure.

Provenance:
  - benchmark/032-openfast/openfast/modules/nwtc-library/src/Polynomial/quartic.f90
    (``SUBROUTINE QuarticRoots``, line 429:
    ``61 h = ABS(REAL(z(2),8)) + ABS(AIMAG(z(2)))``).

Observed failure:
  In free-form Fortran, blanks are significant token separators, so a statement
  label followed by whitespace and an identifier starting with ``h``/``H``
  (e.g. ``61 h = ...``) is a label plus an identifier — never a Hollerith
  constant.  ``FortranLexer._lex_hollerith`` skips spaces/tabs between a digit
  run and ``H``/``h`` even when ``free_format=True``, lexing ``61 h = ...`` as
  a single ``TokenKind.HOLLERITH`` (``'61H = ...   '``) with stripped blank and
  space padding.  ``source_cursor_adapter._token_character_offsets`` then fails
  with ``ValueError: lexer token value cannot be mapped to one exact source
  interval``.
"""

from alforce.lexer.lexer import FortranLexer, TokenKind
from tests.unit._helpers import parse_source_file


def test_free_form_label_before_h_identifier_parses(tmp_path):
    source = tmp_path / "label_h_ident.f90"
    source.write_text("""\
subroutine s(x, y)
   implicit none
   real, intent(in) :: x
   real, intent(out) :: y
   real :: h
   if (x < 0.0) go to 61
   y = x
   return
61 h = abs(x) + 1.0
   if (abs(x) <= h) then
      y = h
   else
      y = -h
   end if
end subroutine s
""")
    parsed = parse_source_file(source)
    assert parsed["status"] == "ok", parsed.get("errors")
    assert len(parsed["units"]) == 1
    unit = parsed["units"][0]
    assert unit["__type__"] == "Subroutine"

    labeled_assigns = [
        stmt
        for stmt in unit["body"]
        if stmt["__type__"] == "Assignment" and stmt["label"] == 61
    ]
    assert len(labeled_assigns) == 1
    assert labeled_assigns[0]["target"]["name"].lower() == "h"


def test_free_form_lexer_does_not_merge_label_and_h_identifier_into_hollerith():
    for src, expected_label, expected_ident in (
        ("61 h = 1.0\n", "61", "h"),
        ("1 h = 1.0\n", "1", "h"),
        ("10 HIGH = 2.0\n", "10", "HIGH"),
    ):
        tokens = FortranLexer(src, "sample.f90", free_format=True).tokenize()
        assert not any(tok.kind is TokenKind.HOLLERITH for tok in tokens), tokens
        assert tokens[0].kind in (TokenKind.INTEGER_LIT, TokenKind.LABEL), tokens
        assert tokens[0].value == expected_label
        assert tokens[1].kind is TokenKind.IDENTIFIER, tokens
        assert tokens[1].value == expected_ident
