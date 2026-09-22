"""Comparing a produced artifact against a golden — with the rules passed IN.

Three copies of this lived in the repo: ``nastran95-benchmark/scripts/
benchmark.py``, ``mystran-benchmark/scripts/benchmark_mystran.py`` and
``scripts_v2/util/f2c_diff.py``.  The first two differ only in their
volatile-line lists; the algorithm — ``_numclose`` and the lockstep loop — is
character-identical between them, and the third says so in its docstring
("aligned with benchmark.py"), which is how a copy announces itself.

So the algorithm lives here once, and the two things that are genuinely a
corpus's own — which lines are volatile, and how much numeric slack the
physics allows — arrive as arguments.  That is the entire difference this
mechanism is for: not a better comparator, but one that does not carry one
corpus's numbers inside it.

THIS IS A MOVE, NOT A REWRITE, and three details are load-bearing enough that
``tests/unit/test_the_comparison_matches_the_scripts_it_replaces.py`` checks
them against the original functions themselves:

* the volatile patterns are REGEXES, matched with ``.search``.  One of
  NASTRAN's is ``^\\d`` — "a line starting with a digit is not compared" —
  which no substring test can express;
* the whitespace collapse does not strip.  ``  A 1.0`` becomes `` A 1.0``
  with its leading space kept, so a line that lost its indentation still
  differs from one that kept it;
* the number pattern takes ``E`` exponents only.  Accepting ``D`` as well
  would change how many numbers a Fed-Fortran line is seen to contain, which
  decides the length check before any value is compared.
"""

from __future__ import annotations

import re

#: Numbers, exactly as the corpora's own scripts spell them: ``1``, ``1.5``,
#: ``.5``, ``1.5E-3``.  ``E`` only — see the module docstring.
_FLOAT_RE = re.compile(r'[-+]?\d*\.?\d+(?:[Ee][-+]?\d+)?|[-+]?\d*\.?\d+')

#: What a number is replaced by when checking that two lines have the same
#: SHAPE.  ``#`` cannot collide with a number's own text.
_MASK = '#'

DEFAULT_RTOL = 0.05
DEFAULT_ATOL = 0.5


def normalize(text: str, drop) -> list[str]:
    """The comparable form of *text*: volatile lines gone, whitespace folded.

    *drop* is an iterable of REGEX SOURCE STRINGS; a line that any of them
    matches is not compared.  Patterns rather than plain text because that is
    what a corpus declares — NASTRAN drops every line starting with a digit,
    and a search for the literal ``'^\\d'`` would drop nothing at all while
    looking entirely reasonable.

    Blank lines disappear and runs of whitespace fold to one space, but
    leading whitespace is NOT stripped: the corpora do not strip it, and
    stripping here would make a line whose indentation changed compare equal
    to one whose indentation did not.
    """
    patterns = [re.compile(p) for p in drop if p]
    kept: list[str] = []
    for raw in text.splitlines():
        s = raw.rstrip()
        if not s.strip():
            continue
        if any(p.search(s) for p in patterns):
            continue
        kept.append(re.sub(r'\s+', ' ', s))
    return kept


def numclose(gen_line: str, base_line: str, *, rtol: float = DEFAULT_RTOL,
             atol: float = DEFAULT_ATOL) -> bool:
    """Whether two comparable lines agree, numerically or exactly.

    The order of the three tests is the whole semantics:

    1. byte equality — the common case, and the only one a non-numeric line
       can pass;
    2. **every** number pair within ``atol`` (absolute) or ``rtol`` (relative
       to the larger magnitude).  ``atol`` is tried first and independently,
       which is what lets a value that is physically zero wobble around zero:
       a ratio test alone rejects two near-zero numbers that differ wildly in
       ratio and not at all in magnitude, and that is the reference
       toolchain's own noise;
    3. the same line with every number masked, so a difference in the
       NON-numeric text still fails even when the numbers line up.
    """
    if gen_line == base_line:
        return True
    gn = [float(m) for m in _FLOAT_RE.findall(gen_line)]
    bn = [float(m) for m in _FLOAT_RE.findall(base_line)]
    if len(gn) != len(bn) or not gn:
        # No numbers, or a different count: only the exact test above could
        # have matched, so this is a difference in shape.
        return False
    for g, b in zip(gn, bn):
        if g == b:
            continue
        d = abs(g - b)
        if d <= atol:
            continue
        if d / max(abs(b), abs(g), 1e-30) > rtol:
            return False
    return _FLOAT_RE.sub(_MASK, gen_line) == _FLOAT_RE.sub(_MASK, base_line)


def lockstep(gen_text: str, base_text: str, *, drop,
             rtol: float = DEFAULT_RTOL, atol: float = DEFAULT_ATOL,
             max_diffs: int | None = None) -> list[tuple]:
    """Compare two artifacts line for line.

    Returns ``(lineno, produced, golden)`` for each disagreement, with the
    literal ``'(missing)'`` on the side that ran short — which side is short
    is the first thing anyone diagnosing this needs, so it is in the data
    rather than inferred from a count.

    *max_diffs* caps the report the way NASTRAN's own script does, with a
    final ``(None, '...', '(<n> more lines)')`` row, so a file that diverged
    everywhere reports the place it started diverging rather than thousands
    of lines.
    """
    gl = normalize(gen_text, drop)
    bl = normalize(base_text, drop)
    diffs: list[tuple] = []
    for i in range(max(len(gl), len(bl))):
        if i >= len(gl):
            diffs.append((i, '(missing)', bl[i]))
        elif i >= len(bl):
            diffs.append((i, gl[i], '(missing)'))
        elif gl[i] != bl[i] and not numclose(gl[i], bl[i], rtol=rtol, atol=atol):
            diffs.append((i, gl[i], bl[i]))
        if max_diffs is not None and len(diffs) >= max_diffs:
            more = max(len(gl), len(bl)) - i - 1
            if more > 0:
                diffs.append((None, '...', f'({more} more lines)'))
            break
    return diffs
