"""IMPLICIT rule with an identifier kind selector is misread as a letter list.

Provenance:
  - benchmark/028-tblite/tblite/build/_deps/s-dftd3-src/src/dftd3/gcp.f90
    (subroutine g1s1s and siblings: ``implicit real(wp) (t)`` where ``wp`` is
    the integer kind parameter imported via ``use mctc_env, only : wp``)

Root cause:
  After the IMPLICIT type-spec head, ``_implicit_selector_ahead`` in
  ``src/alforce/parser/unit_kernel.py`` only recognises a kind selector when
  it contains an integer literal, ``=`` or nested parentheses.  ``real(wp)``
  has an identifier selector followed by the letter-spec list ``(t)``, so the
  parser leaves the selector unconsumed and ``_step_implicit_ranges`` rejects
  ``wp`` as "not a letter or letter range".
"""

from __future__ import annotations

from tests.unit._helpers import parse_source_file


def test_implicit_rule_named_kind_selector_parses(tmp_path):
    src = tmp_path / "gap_implicit_kind_selector_named_kind.f90"
    src.write_text(
        "module gap_implicit_kind\n"
        "   integer, parameter :: wp = 8\n"
        "contains\n"
        "   subroutine g1s1s()\n"
        "      implicit real(wp) (t)\n"
        "      t = 1.0_wp\n"
        "   end subroutine g1s1s\n"
        "end module gap_implicit_kind\n"
    )
    parsed = parse_source_file(src)
    assert parsed["status"] == "ok", parsed.get("errors")
    declarations = parsed["units"][0]["contains"][0]["body"]
    implicit = [d for d in declarations if d.get("var_type") == "IMPLICIT"]
    assert len(implicit) == 1
    rules = implicit[0]["implicit_rules"]
    assert "t" in rules and rules["t"][0] == "REAL", rules
