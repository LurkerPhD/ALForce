"""OpenFAST EDD NWTC_IO (modules/nwtc-library/src/NWTC_IO.f90), parse failure.

Provenance:
  - benchmark/032-openfast/openfast/modules/nwtc-library/src/NWTC_IO.f90
    (``SUBROUTINE CheckIOS``, lines 1369-1379: ``SELECTCASE ( VarType )``
    paired with ``ENDSELECT`` inside an ``IF ... ELSE IF ... ELSE ... END IF``
    construct).

Observed failure:
  Fortran 2018 6.3.2.2 Table 6.2 allows optional blanks between ``SELECT`` and
  ``CASE`` (``SELECTCASE``) in free-form source just like ``ENDSELECT``.
  Because ``SELECTCASE`` is not recognized as a ``SELECT CASE`` construct
  header, no ``SelectCaseFrame`` is opened, so the matching ``ENDSELECT``
  boundary closes the enclosing ``IF``/``SUBROUTINE`` prematurely and the
  following ``ELSE`` triggers ``unexpected boundary Else inside PROGRAM``.
"""

from tests.unit._helpers import parse_source_file


def test_free_form_unspaced_selectcase_inside_if_else(tmp_path):
    source = tmp_path / "selectcase_if.f90"
    source.write_text("""\
subroutine check_ios(ios, var_type, code)
   implicit none
   integer, intent(in) :: ios, var_type
   integer, intent(out) :: code

   if (ios < 0) then
      code = -1
   else if (ios > 0) then
      selectcase (var_type)
      case (1)
         code = 10
      case (2)
         code = 20
      case default
         code = 99
      endselect
   else
      code = 0
   end if
end subroutine check_ios
""")
    parsed = parse_source_file(source)
    assert parsed["status"] == "ok", parsed.get("errors")
    assert len(parsed["units"]) == 1
    unit = parsed["units"][0]
    assert unit["__type__"] == "Subroutine"

    if_blocks = [stmt for stmt in unit["body"] if stmt["__type__"] == "IfBlock"]
    assert len(if_blocks) == 1
    outer_if = if_blocks[0]
    assert len(outer_if["then_body"]) == 1
    assert len(outer_if["else_if_blocks"]) == 1
    assert len(outer_if["else_body"]) == 1

    elseif_body = outer_if["else_if_blocks"][0]["then_body"]
    assert len(elseif_body) == 1
    select_stmt = elseif_body[0]
    assert select_stmt["__type__"] == "SelectCase"
    assert select_stmt["expression"] is not None
    assert len(select_stmt["cases"]) == 2
    assert len(select_stmt["default_body"]) == 1
