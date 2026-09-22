"""The primitives moved, the behaviour must not have.

Two implementations are being replaced by one.  "It runs green" is not
evidence that the move was faithful — a comparator that is slightly more
permissive passes every test the old one passed and quietly stops catching
something.  So this compares the new primitives against the OLD FUNCTIONS
THEMSELVES, imported from the scripts they live in, over cases chosen to hit
each branch.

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

import importlib.util
import sys
from pathlib import Path

import pytest

from scripts_v2.edd import compare

REPO = Path(__file__).resolve().parents[2]
_SCRIPTS = {
    'nastran95': REPO / '.github/skills/nastran95-benchmark/scripts/benchmark.py',
    'mystran': REPO / '.github/skills/mystran-benchmark/scripts/benchmark_mystran.py',
}


def _load(which: str):
    """Import a corpus's own benchmark script as a module."""
    path = _SCRIPTS[which]
    spec = importlib.util.spec_from_file_location(f'_orig_{which}', path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope='module')
def nastran():
    return _load('nastran95')


@pytest.fixture(scope='module')
def mystran():
    return _load('mystran')


# ── the volatile-line lists are regexes ───────────────────────

def _patterns(mod) -> list[str]:
    """The module's own declared patterns, as source strings."""
    for name in ('_VOLATILE_PATTERNS', 'FILTERS'):
        got = getattr(mod, name, None)
        if got:
            return [p.pattern for p in got]
    raise AssertionError('no pattern list found')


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
    mod = _load(which)
    drop = _patterns(mod)
    # NASTRAN's filter takes LINES; MYSTRAN's takes TEXT.  Feed each its own.
    theirs = (mod.filter_lines(_PROBE.splitlines(True))
              if which == 'nastran95'
              else mod.filter_lines(_PROBE))
    mine = compare.normalize(_PROBE, drop=drop)

    assert mine == theirs


@pytest.mark.parametrize('which', ['nastran95', 'mystran'])
def test_the_leading_space_survives_the_whitespace_collapse(which):
    """Neither script strips; a lost indentation must still be a difference."""
    mod = _load(which)
    drop = _patterns(mod)
    text = '   A 1.0\n'
    theirs = (mod.filter_lines(text.splitlines(True))
              if which == 'nastran95' else mod.filter_lines(text))

    assert compare.normalize(text, drop=drop) == theirs
    assert theirs == [' A 1.0'], 'the collapse must not strip'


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
    mod = _load(which)

    assert compare.numclose(gen, base, rtol=0.05, atol=0.5) == \
        mod._numclose(gen, base, 0.05, 0.5), (which, gen, base)


@pytest.mark.parametrize('gen,base', _PAIRS)
def test_numclose_agrees_at_a_TIGHTER_tolerance_too(gen, base):
    """The tolerance is a parameter, so agreement must hold across it."""
    mod = _load('mystran')

    assert compare.numclose(gen, base, rtol=1e-9, atol=0.0) == \
        mod._numclose(gen, base, 1e-9, 0.0), (gen, base)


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
    mod = _load(which)
    drop = _patterns(mod)
    if which == 'nastran95':
        theirs_ok, theirs = mod.compare_outputs(gen, base, rtol=0.05)
    else:
        theirs_ok, theirs = mod.compare_outputs(gen, base, rtol=0.05)
        # MYSTRAN's adds a per-table physical-column layer on top; only the
        # line-lockstep part is what moved, so compare on plain text with no
        # recognised table titles.
    mine = compare.lockstep(gen, base, drop=drop, rtol=0.05, atol=0.5)

    assert (not mine) == theirs_ok, (which, gen, base, mine, theirs)
    assert [(a, b, c) for a, b, c in mine] == \
        [(a, b, c) for a, b, c in theirs if a is not None], (which, gen, base)
