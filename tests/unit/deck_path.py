"""Locating an ``e2e_single`` deck from a unit test.

A unit test that drives the whole pipeline needs a Fortran deck as its input,
and the deck has to be one the e2e suite already carries — a private copy would
drift away from the corpus the gate runs.

The tree keeps the suite in two halves: ``tests/e2e_single/`` holds the cases
that are still RED, and ``.parked/e2e_single/`` holds the ones that pass.  A
deck moves between them as it is fixed or regresses, so a test that pins a
literal path breaks whenever its fixture is on the other side — and it breaks
as a MISSING FILE, which reads like a broken check rather than a moved input.

Resolving through both trees asks only "does the suite carry this deck", which
is the question the test actually has.
"""

from pathlib import Path

_TESTS = Path(__file__).resolve().parents[1]
_REPO = _TESTS.parent

#: Where the suite's decks live, in the order a lookup tries them: the active
#: corpus first, so a deck that is back in the gate is the one measured.
DECK_DIRS = (_TESTS / "e2e_single", _REPO / ".parked" / "e2e_single")


def deck_path(name: str) -> Path:
    """The path of *name* in whichever half of the suite carries it.

    Raises ``FileNotFoundError`` naming both directories when neither does:
    a deck that is in neither tree is a fixture the suite does not have, and
    saying so is different from silently measuring something else.
    """
    for directory in DECK_DIRS:
        candidate = directory / name
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(
        f"{name} is in neither " + " nor ".join(str(d) for d in DECK_DIRS))
