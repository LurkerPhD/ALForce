"""A header that ``common.h`` includes must not include ``common.h`` back.

Why this is a real defect and not style: the runtime headers are reachable
under TWO spellings in a build.  A generated unit includes
``"runtime/common.h"``, and with the build's ``-I <cpp_candidates>`` that
resolves through ``cpp_candidates/runtime`` — a SYMLINK to ``src/runtime``.
A header inside ``src/runtime`` that says ``#include "common.h"`` resolves
the same file through ``-I src`` instead.  Two spellings of one file defeat
``#pragma once``, so ``common.h`` is entered twice and every definition in
it is redefined.

Measured, not hypothetical: ``namelist.h`` carried exactly that
back-include and it killed 370 LAPACK units at the baseline build

    error: redefinition of 'void f2c_strcpy(char*, size_t, const char*, size_t)'
    ... in build_lapack/curr/cpp_candidates/TESTING/EIG/dget54.cpp

while NASTRAN and MYSTRAN were unaffected (their layouts do not put
``runtime/`` under an include root), which is why only the gate's TEST 5
ever saw it.

The rule is cheap to check and cannot be caught by compiling a single
header — the cycle only bites when a generated unit's include path and the
header's own include path differ.
"""

from pathlib import Path

RUNTIME = Path(__file__).resolve().parents[2] / 'src' / 'alforce' / 'runtime'
COMMON = RUNTIME / 'common.h'


def _included_by(path: Path) -> list[str]:
    """The ``#include "..."`` names in *path*, in order."""
    out = []
    for line in path.read_text(errors='replace').splitlines():
        s = line.strip()
        if s.startswith('#include "'):
            out.append(s.split('"')[1])
    return out


def test_headers_that_common_includes_do_not_include_common_back():
    direct = [n for n in _included_by(COMMON) if not n.startswith('runtime/')]
    assert direct, 'common.h includes nothing — the check would be vacuous'

    offenders = []
    for name in direct:
        child = RUNTIME / name
        if not child.is_file():
            continue
        # `common.h`, `./common.h` and a path ending in `/common.h` are all
        # the same file under a different spelling — which is the bug.
        for inc in _included_by(child):
            if inc.split('/')[-1] == 'common.h':
                offenders.append(f'{name} -> #include "{inc}"')

    assert not offenders, (
        'a header included BY common.h includes common.h back; under the '
        'build\'s two include spellings (cpp_candidates/runtime is a symlink '
        'to src/runtime) that defeats #pragma once and redefines everything:\n'
        + '\n'.join(offenders))


def test_namelist_specifically_does_not_reintroduce_the_cycle():
    # The one that actually broke TEST 5.  Pinned by name so a future edit
    # that "helpfully" adds the include fails here rather than in a gate run
    # 40 minutes later.
    assert not any(i.split('/')[-1] == 'common.h'
                   for i in _included_by(RUNTIME / 'namelist.h'))
