"""Assumed-shape declarations preserve explicit lower bounds."""

from alforce.lexer.lexer import FortranLexer
from alforce.parser.parser import FortranParser


def test_dimension_attribute_accepts_explicit_lower_and_omitted_upper() -> None:
    source_path = "assumed-shape-lower-bound.f90"
    source = (
        "subroutine f(x)\n"
        "integer, dimension(3:) :: x\n"
        "end subroutine f\n"
    )
    parser = FortranParser(
        FortranLexer(source, source_path, free_format=True).tokenize(),
        source_path)

    units = parser.parse()

    assert parser.errors == []
    assert len(units) == 1
    assert units[0].body[0].dimension == [[3, ":"]]
    assert units[0].body[0].variables[0].dimension == [[3, ":"]]
