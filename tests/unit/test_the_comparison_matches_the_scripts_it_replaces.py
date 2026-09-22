"""The primitives moved, the behaviour must not have.

Two implementations were replaced by one.  "It runs green" is not evidence
that the move was faithful — a comparator that is slightly more permissive
passes every test the old one passed and quietly stops catching something.

So the old programs' behaviour was RECORDED before they were retired, over
cases chosen to hit each branch, and this compares the new primitives against
that record.  The record is data (``fixtures/comparison_recorded.json``), not
an import: the programs it came from are gone, and a test that needed them
would have kept them alive.

Three ways a rewrite of this kind goes wrong, all found this way and pinned
below:

* the volatile-line list is a list of REGEXES (``^\\d``, ``^\\s*R\\s*=\\s*\\d+``)
  — matching them as substrings silently stops dropping the lines the corpus
  declared volatile;
* the whitespace collapse does NOT strip: ``  A 1.0`` becomes `` A 1.0`` with
  its leading space kept, so a line that lost its indentation still differs
  from one that kept it.  Adding a ``.strip()`` makes the comparison accept a
  layout change the corpus did not allow;
* the number pattern matches ``E`` exponents only.  Accepting ``D`` too
  changes how many numbers a Fed-Fortran line contains, which changes the
  number-count branch before any value is compared.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts_v2.edd import compare

REPO = Path(__file__).resolve().parents[2]
_RECORDED = json.loads(
    (Path(__file__).resolve().parent / 'fixtures'
     / 'comparison_recorded.json').read_text())

_BY_NAME = {'nastran95': 'nastran95', 'mystran': 'mystran'}


def _recorded(which: str) -> dict:
    return _RECORDED['corpora'][_BY_NAME[which]]


# ── the volatile-line lists are regexes ───────────────────────

def _patterns(which: str) -> list[str]:
    """The patterns that corpus declared, as the record holds them."""
    return _recorded(which)['drop']


#: Lines that exercise each declared pattern, plus lines that must survive.
_PROBE = (
    '  PAGE 1\n'
    '  DATE: 09/22/26\n'
    '  END TIME: 12: 0: 0\n'
    '  TOTAL WALL CLOCK TIME = 1.0\n'
    '1234567\n'                      # NASTRAN's ^\d — dropped
    '  R  = 3\n'                     # NASTRAN's ^\s*R\s*=\s*\d+
    '  C  = 1  CBAR  = 2\n'
    'MYSTRAN Version 15.0\n'
    'MYSTRAN BEGIN\n'
    'Total CPU time = 3.191s\n'
    '  DISPLACEMENT  1.0   2.0\n'
    '  ELEMENT STRESSES IN LOCAL COORD SYSTEM\n'
    '  1.0   2.0\n'                  # MYSTRAN's ^\s*\d+\s*$ — dropped
    'NORMAL TERMINATION\n'
)


@pytest.mark.parametrize('which', ['nastran95', 'mystran'])
def test_filtering_agrees_with_the_script_it_replaces(which):
    rec = _recorded(which)
    their_filtered = rec['normalize']['filtered']

    mine = compare.normalize(_PROBE, drop=rec['drop'])

    assert mine == their_filtered


@pytest.mark.parametrize('which', ['nastran95', 'mystran'])
def test_the_leading_space_survives_the_whitespace_collapse(which):
    """Neither script strips; a lost indentation must still be a difference."""
    rec = _recorded(which)
    text = rec['leading_space']['text']

    assert compare.normalize(text, drop=rec['drop']) == \
        rec['leading_space']['filtered']
    assert rec['leading_space']['filtered'] == [' A 1.0'], \
        'the collapse must not strip'


# ── the numeric comparison ────────────────────────────────────

_PAIRS = [
    ('A 1.0', 'A 1.0'),
    ('A 1.0', 'A 1.4'),
    ('A 0.0001', 'A 0.4'),
    ('A 100.0', 'A 104.0'),
    ('A 100.0', 'A 105.0'),
    ('A 100.0', 'A 200.0'),
    ('A 1.0 2.0', 'A 1.0'),
    ('A 1.0', 'A 1.0 2.0'),
    ('DISPLACEMENT 1.0', 'VELOCITY 1.0'),
    ('NORMAL TERMINATION', 'NORMAL TERMINATION'),
    ('NORMAL TERMINATION', 'FATAL ERROR'),
    ('A 1.5D-3', 'A 1.5D-3'),
    ('A 1.5D-3', 'A 1.5E-3'),
    ('', ''),
    ('A -1.0', 'A 1.0'),
    ('A 1.0E+00', 'A 1.0001E+00'),
]


@pytest.mark.parametrize('which', ['nastran95', 'mystran'])
@pytest.mark.parametrize('gen,base', _PAIRS)
def test_numclose_agrees_with_the_script_it_replaces(which, gen, base):
    rec = _recorded(which)

    assert compare.numclose(gen, base, rtol=0.05, atol=0.5) == \
        rec['numclose']['results'][_index_of(gen, base)], \
        (which, gen, base)


@pytest.mark.parametrize('gen,base', _PAIRS)
def test_numclose_agrees_at_a_TIGHTER_tolerance_too(gen, base):
    """The tolerance is a parameter, so agreement must hold across it."""
    rec = _recorded('mystran')['numclose_tight']

    assert compare.numclose(gen, base, rtol=1e-9, atol=0.0) == \
        rec['results'][_index_of(gen, base)], (gen, base)


# ── the lockstep ──────────────────────────────────────────────

_DOCS = [
    ('A 1.0\nB 2.0\n', 'A 1.0\nB 2.0\n'),
    ('A 1.0\n', 'A 1.0\nB 2.0\n'),
    ('A 1.0\nC 9.0\n', 'A 1.0\n'),
    ('A 1.0\nB 200.0\n', 'A 1.0\nB 2.0\n'),
    ('  PAGE 1\nA 1.0\n', '  PAGE 1\nA 1.0\n'),
    ('\n\nA 1.0\n', 'A 1.0\n'),
]


@pytest.mark.parametrize('which', ['nastran95', 'mystran'])
@pytest.mark.parametrize('gen,base', _DOCS)
def test_lockstep_agrees_with_the_scripts_lockstep(which, gen, base):
    rec = _recorded(which)
    case = rec['lockstep']['cases'][_index_of_doc(gen, base)]

    mine = compare.lockstep(gen, base, drop=rec['drop'], rtol=0.05, atol=0.5)

    assert (not mine) == case['ok'], (which, gen, base, mine, case)
    assert [[a, b, c] for a, b, c in mine] == \
        [d for d in case['diffs'] if d[0] is not None], (which, gen, base)


def _index_of(gen: str, base: str) -> int:
    """Where this pair sits in the recorded run — the record is positional."""
    return _PAIRS.index((gen, base))


def _index_of_doc(gen: str, base: str) -> int:
    return _DOCS.index((gen, base))
