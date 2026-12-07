"""Parser liveness + kind-prefixed character literal.

Two root causes, both reached from
``tests/e2e_single/gap_kind_prefixed_char_literal.f90``:

1. ``ck_'()'`` — a CHARACTER literal with a KIND prefix (F2018 R724) — was
   not recognized.  The expression stopped at the kind word (``ck_``) and
   left the quoted run behind as a separate token.

2. A construct-body loop that ignores ``parse_statement``'s ``None`` result
   then re-parsed that stranded token forever: 100 % CPU, no output, no
   diagnostic.  A hang is invisible to a test runner until it times out, so
   the guard that replaced it (``FortranParser._require_progress``) needs a
   test that FAILS rather than hangs when the guard is removed — hence the
   alarm watchdog below.
"""

import signal

from alforce.lexer.lexer import tokenize
from alforce.parser.parser import FortranParser


def _parse(src):
    p = FortranParser(tokenize(src, source_file="t.f90", free_format=True))
    return p, p.parse()


def test_kind_prefixed_char_literal_is_a_character_literal():
    """``ck_'()'`` → a CHARACTER literal whose value is ``'()'``."""
    p, units = _parse("program p\n  v = ck_'()'\nend program p\n")
    assert not p.errors, p.errors
    value = units[0].body[0].value
    assert value.lit_type == "CHARACTER"
    assert value.value == "'()'"


def test_kind_prefixed_char_literal_accepts_digit_and_quoted_forms():
    """Digit-string kind and double quotes are the same construct (R724)."""
    for src, expected in (("v = 1_'ab'", "'ab'"), ('v = ck_"ab"', '"ab"')):
        p, units = _parse(f"program p\n  {src}\nend program p\n")
        assert not p.errors, (src, p.errors)
        assert units[0].body[0].value.value == expected


def test_unrecognized_statement_in_select_body_fails_instead_of_hanging():
    """A stranded token in a SELECT body must be reported, not spun on.

    Without the progress guard this test does not fail — it never returns.
    The watchdog converts that hang into a failure, so a build that lost the
    guard is caught here instead of by a test runner timing out.
    """
    src = ("program p\n  integer :: k\n  k = 1\n  select case (k)\n"
           "  case (1)\n    'orphan'\n  end select\nend program p\n")

    def _watchdog(signum, frame):
        raise AssertionError(
            "parser did not terminate — the construct-body progress guard "
            "is missing (see FortranParser._require_progress)")

    signal.signal(signal.SIGALRM, _watchdog)
    signal.alarm(10)
    try:
        p, units = _parse(src)
    finally:
        signal.alarm(0)

    assert len(units) == 1 and units[0].name == "p"
