"""nceplibs-w3emc EDD getgb1 (src/getgb1.f), parse failure.

src/getgb1.f writes ``DOWHILE(LGRIB.EQ.0.AND.KJ.LT.NNUM)`` inside an
``IF ... THEN ... ELSE ... ENDIF`` block in fixed-form Fortran (where blanks
between keywords are optional). Because ``DOWHILE`` is not split/recognized as
a ``DO WHILE`` construct header, it is dropped and the matching ``ENDDO``
closes the enclosing ``IF``/``SUBROUTINE`` prematurely, so the following
``ELSE`` triggers ``unexpected boundary Else inside PROGRAM``.
"""

from tests.unit._helpers import parse_source_file


def test_fixed_form_unspaced_dowhile_inside_if_else(tmp_path):
    source = tmp_path / "dowhile_if.f"
    source.write_text("""\
      SUBROUTINE S(N, I)
      INTEGER N, I
      I = 0
      IF (N .GT. 0) THEN
        DOWHILE(I .LT. N)
          I = I + 1
        ENDDO
      ELSE
        I = -1
      ENDIF
      END
""")
    parsed = parse_source_file(source)
    assert parsed["status"] == "ok", parsed.get("errors")
    assert len(parsed["units"]) == 1
    unit = parsed["units"][0]
    assert unit["__type__"] == "Subroutine"
    if_blocks = [stmt for stmt in unit["body"] if stmt["__type__"] == "IfBlock"]
    assert len(if_blocks) == 1
    then_body = if_blocks[0]["then_body"]
    else_body = if_blocks[0]["else_body"]
    assert len(then_body) == 1
    assert then_body[0]["__type__"] == "DoLoop"
    assert then_body[0]["is_do_while"] is True
    assert then_body[0]["while_condition"] is not None
    assert len(then_body[0]["body"]) == 1
    assert len(else_body) == 1
