"""nceplibs-w3emc EDD makwmo (src/makwmo.f), parse failure.

src/makwmo.f declares ``CHARACTER * 1 HEADER (*)`` in fixed-form Fortran.
In ``FortranLexer._lex_hollerith``, the guard against treating a length/kind
specifier as a Hollerith count only checks ``text[i - 1] == '*'``. With a space
between ``*`` and ``1``, the lexer skips the space between ``1`` and ``HEADER``
and emits ``TokenKind.HOLLERITH`` (``'1HE'``), causing the declaration parser
to fail with ``unexpected token in variable list``.
"""

from tests.unit._helpers import parse_source_file


def test_fixed_form_spaced_star_char_len_before_h_name(tmp_path):
    source = tmp_path / "spaced_star_char.f"
    source.write_text("""\
      SUBROUTINE S(HEADER)
      CHARACTER * 1 HEADER (*)
      HEADER(1) = 'A'
      END
""")
    parsed = parse_source_file(source)
    assert parsed["status"] == "ok", parsed.get("errors")
    assert len(parsed["units"]) == 1
    unit = parsed["units"][0]
    assert unit["__type__"] == "Subroutine"
    decls = [stmt for stmt in unit["body"] if stmt["__type__"] == "Declaration"]
    assert len(decls) == 1
    decl = decls[0]
    assert decl["var_type"] == "CHARACTER"
    assert decl["length"] == 1
    assert len(decl["variables"]) == 1
    var = decl["variables"][0]
    assert var["name"] == "HEADER"
    assert var["char_len"] == 1
    assert var["dimension"] == [["*"]]
