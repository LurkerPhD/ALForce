"""`SELECT CASE` over a CHARACTER must not emit a C++ `switch`.

Fortran's `SELECT CASE` accepts a CHARACTER selector, and NASTRAN-95's
`mds/nastran.f90` uses one to parse its command line:

    select case (trim(theArg))
    case ('-o')
    ...
    case ('-l')
    ...
    end select

A C++ `switch` requires an integral controlling expression, so the emitted
code did not compile:

    nastran.cpp:191:30: error: switch quantity not an integer

The lowering already knew how to emit an if-else chain — it does so for open
range selectors like `(: H)`, which have no `switch` equivalent — but the
dispatch asked only "is there an open range?", so a CHARACTER selector that
is not a range took the `switch` path.

`mds/nastran.f90` is the unit this surfaced in, and it is the one unit the
old per-corpus builder never compiled: it put `nastran.f90` on the link line
and let gfortran build it, so every defect in it stayed invisible until the
build came from the protocol and compiled `nastran.cpp` like any other unit.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
RUNTIME = REPO / 'src'


def _convert_and_compile(tmp_path: Path, source: str) -> subprocess.CompletedProcess:
    """Convert *source* through the real pipeline, then compile it."""
    src = tmp_path / 'src' / 'SRC'
    src.mkdir(parents=True, exist_ok=True)
    (src / 'p.f90').write_text(source)
    out = tmp_path / 'out'
    r = subprocess.run(
        ['python3', str(REPO / 'scripts_v2' / 'run_pipeline.py'), str(src),
         '-o', str(out)],
        capture_output=True, text=True, timeout=900)
    cpps = list(out.rglob('p.cpp'))
    assert cpps, ('no p.cpp emitted:\n' + (r.stdout or '')[-1500:])

    cxx = shutil.which('c++') or shutil.which('g++')
    if cxx is None:
        pytest.skip('a C++ compiler is required')
    return subprocess.run(
        [cxx, '-std=c++17', '-fsyntax-only', '-w',
         f'-I{RUNTIME}', f'-I{out}', str(cpps[0])],
        capture_output=True, text=True, timeout=300)


def test_a_character_selector_compiles(tmp_path):
    """The shape NASTRAN-95 uses: a command-line parser over CHARACTER."""
    r = _convert_and_compile(tmp_path, """program p
  implicit none
  character(len=80) :: thearg
  thearg = '-o'
  select case (trim(thearg))
  case ('-o')
     print *, 'output'
  case ('-l')
     print *, 'log'
  case default
     print *, 'other'
  end select
end program p
""")
    assert r.returncode == 0, (
        'a CHARACTER select did not compile:\n' + r.stderr[-1500:])


def test_an_integer_selector_still_uses_a_switch(tmp_path):
    """The other side, asserted so the fix cannot be 'make everything an
    if-chain': an INTEGER select has a switch equivalent and should keep it.
    """
    src = tmp_path / 'src' / 'SRC'
    src.mkdir(parents=True, exist_ok=True)
    (src / 'p.f90').write_text("""program p
  implicit none
  integer :: k
  k = 2
  select case (k)
  case (1)
     print *, 'one'
  case (2)
     print *, 'two'
  end select
end program p
""")
    out = tmp_path / 'out'
    subprocess.run(
        ['python3', str(REPO / 'scripts_v2' / 'run_pipeline.py'), str(src),
         '-o', str(out)],
        capture_output=True, text=True, timeout=900)
    text = next(out.rglob('p.cpp')).read_text()
    assert 'switch' in text, (
        'an INTEGER select lost its switch — it has a C++ equivalent and '
        'should keep it:\n' + text[-800:])


def test_two_if_chain_selects_in_one_function_keep_distinct_temporaries(
        tmp_path):
    """Two SELECTs lowered to if-chains in ONE function scope must not share
    the chain's temporary.

    NASTRAN-95's `nastran_cmd_line` holds both shapes back to back:

        select case (status)          ! open ranges -> if-chain, integer
        case (1:) / case (:-1) / case default
        ...
        select case (trim(theArg))    ! CHARACTER -> if-chain
        case ('-o') / case ('-l') / case default

    The chain's temporary was the FIXED name `_f2c_sw_val`, and
    `_dedup_unit_body` keeps only the first declaration of a repeated name in
    a function scope — so the second chain's declaration was dropped and its
    comparisons ran against the FIRST chain's `f2c_i4`:

        nastran.cpp:191: error: ISO C++ forbids comparison between pointer
                                and integer [-fpermissive]

    A unique name per SELECT is what makes each chain's temporary its own.
    """
    r = _convert_and_compile(tmp_path, """program p
  implicit none
  integer :: status
  character(len=80) :: thearg
  status = 0
  thearg = '-o'
  select case (status)
  case (1:)
     print *, 'high'
  case (:-1)
     print *, 'low'
  case default
     print *, 'zero'
  end select
  select case (trim(thearg))
  case ('-o')
     print *, 'out'
  case ('-l')
     print *, 'log'
  case default
     print *, 'other'
  end select
end program p
""")
    assert r.returncode == 0, (
        'two if-chain SELECTs in one function did not compile:\n'
        + r.stderr[-1500:])
