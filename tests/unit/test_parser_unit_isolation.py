"""Unit tests for parser per-unit state isolation (audit finding 5).

``_param_values`` / ``_namelist_groups`` / ``_pending_decls`` are
parser-internal, unit-scoped state.  They must be reset at every
top-level unit boundary so unit A's PARAMETER (N=5) cannot leak into
unit B's CHARACTER*(N), and a multi-block COMMON that is the last
statement of unit A must not leak into unit B's body.
"""

from src.lexer.lexer import tokenize
from src.parser.parser import FortranParser


def _parse(src, free_format=False):
    p = FortranParser(tokenize(src, source_file="t.f",
                               free_format=free_format))
    ast = p.parse()
    return p, ast


def _declarations_of(unit):
    """Return (var_type, char_len or common_name) pairs of declarations."""
    out = []
    for s in getattr(unit, "body", []):
        vt = getattr(s, "var_type", "")
        if vt == "CHARACTER":
            out.append(("CHARACTER", getattr(s, "length", 0)))
        elif vt == "COMMON":
            out.append(("COMMON", getattr(s, "common_name", "")))
    return out


def test_param_values_reset_between_units():
    # unit_a defines PARAMETER N=3; unit_b declares CHARACTER*(N) BEFORE
    # its own PARAMETER N=8.  If _param_values leaked, unit_b's length
    # would resolve to 3 (unit_a's stale value).  With the per-unit reset
    # the name is simply unresolved at that point — carried forward in
    # ``length_name`` for CharLenResolutionPass, never the old unit's
    # value and never silently degraded to an assumed-length (-1) marker.
    # (Fortran itself requires the PARAMETER to precede use, so the
    # pre-declaration use is only meaningful to the parser.)
    src = """      subroutine unit_a
      parameter (n = 3)
      character*(n) sa
      end
      subroutine unit_b
      character*(n) sb
      parameter (n = 8)
      end
"""
    _, ast = _parse(src)
    assert len(ast) == 2, f"expected 2 units, got {len(ast)}"
    a_decls = _declarations_of(ast[0])
    b_decls = _declarations_of(ast[1])
    # unit_a resolves N=3 within its own unit.
    a_chars = [ln for vt, ln in a_decls if vt == "CHARACTER"]
    assert a_chars == [3], f"unit_a CHARACTER length wrong: {a_chars}"
    # unit_b must NOT see unit_a's N=3 (leak); the length stays unresolved
    # (0) with the symbol preserved in length_name.
    b_chars = [ln for vt, ln in b_decls if vt == "CHARACTER"]
    assert b_chars == [0], f"unit_b CHARACTER length leaked old value: {b_chars}"
    b_char_decls = [s for s in ast[1].body
                    if getattr(s, "var_type", "") == "CHARACTER"]
    assert b_char_decls, "expected unit_b CHARACTER declaration"
    assert getattr(b_char_decls[0], "length_name", "") == "n", \
        "unit_b CHARACTER length symbol must be preserved, not dropped"


def test_pending_common_drained_into_own_unit():
    # The second block of a multi-block COMMON is stored in _pending_decls
    # and drained by the next statement.  When the COMMON is the unit's
    # LAST statement, the pending decl must be flushed into THAT unit's
    # body (via the END handler), never into the next unit.
    src = """      subroutine unit_a
      integer j, m
      common /y/ j /w/ m
      end
      subroutine unit_b
      integer k
      k = 7
      end
"""
    _, ast = _parse(src)
    assert len(ast) == 2, f"expected 2 units, got {len(ast)}"
    a_commons = [cn for vt, cn in _declarations_of(ast[0]) if vt == "COMMON"]
    b_commons = [cn for vt, cn in _declarations_of(ast[1]) if vt == "COMMON"]
    assert a_commons == ["y", "w"], f"unit_a COMMON blocks wrong: {a_commons}"
    assert b_commons == [], f"unit_b leaked COMMON blocks: {b_commons}"
