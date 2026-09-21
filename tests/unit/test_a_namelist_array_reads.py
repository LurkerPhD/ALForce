"""A NAMELIST array must be readable, not only a NAMELIST scalar.

NASTRAN-95 declares two arrays and reads them by name, which the emitter
writes as one `add("ftn", ftn)` / `add("sof", sof)`:

    character(len=80), dimension(11:21) :: ftn
    character(len=80), dimension(10)    :: sof

    nastran.cpp:339: error: no matching function for call to
        'f2c::namelist_read_builder::add(const char [4],
                                         f2c::arr<f2c::fstring<80> >&)'

The reader had overloads for INTEGER, REAL and a single `fstring<N>`, but not
for an array of strings — so every array namelist in the corpus failed to
compile.

What the reader must accept is what the corpus's own deck
(`benchmarks/NASTRAN-95/bin/nastran.nml`) actually writes, and it is worth
spelling out, because the first fix was written against a guessed spelling
(`FTN = 'a','b','c'`) that no deck in the tree uses:

    &memory
      dbmem = 12000000          <- blanks on BOTH sides of `=`
      ocmem =  2000000
    /
    &funits
      ftn(11) = 'NONE'          <- ONE element per line, SUBSCRIPTED
      ftn(12) = 'NONE'
      ...
      ftn(21) = 'NONE'
    /

Three facts follow.  The name is followed by blanks and then `=` (and may be
subscripted), so matching the literal `FTN=` finds nothing.  An array is
filled element by element, not by a comma-separated run — the run spelling is
legal Fortran and still works, but it is the subscription that is exercised.
And every group's header must be matched by NAME, because a builder reads
several groups from one stream and must skip the ones ahead of it.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
RUNTIME = REPO / 'src'

_PROLOGUE = '#include "runtime/common.h"\n#include "runtime/namelist.h"\n#include <cstdio>\n'


def _run(tmp_path: Path, body: str) -> subprocess.CompletedProcess:
    """Compile and RUN a probe against the real runtime headers."""
    cxx = shutil.which('c++') or shutil.which('g++')
    if cxx is None:
        pytest.skip('a C++ compiler is required')
    src = tmp_path / 'probe.cpp'
    src.write_text(_PROLOGUE + 'int main() {\n' + body + '  return 0;\n}\n')
    exe = tmp_path / 'probe'
    build = subprocess.run(
        [cxx, '-std=c++17', '-w', f'-I{RUNTIME}', str(src), '-o', str(exe)],
        capture_output=True, text=True, timeout=300)
    if build.returncode != 0:
        pytest.fail('probe did not compile:\n' + build.stderr[-1500:])
    return subprocess.run([str(exe)], capture_output=True, text=True, timeout=120)


def test_a_namelist_array_reads_a_comma_separated_run(tmp_path):
    r = _run(tmp_path, r'''
    FILE* f = tmpfile();
    fputs("&funits\n  ftn = 'aa','bb','cc'\n/\n", f);
    rewind(f);
    f2c::arr<f2c::fstring<80>> ftn(3);
    f2c_i4 ios = -1;
    {
        f2c::namelist_read_builder b(f, "funits");
        b.add("ftn", ftn).iostat(ios);
    }
    printf("ios=%d a='%s' b='%s' c='%s'\n", (int)ios,
           ftn(1).substr(0, 2).c_str(), ftn(2).substr(0, 2).c_str(),
           ftn(3).substr(0, 2).c_str());
''')
    assert r.returncode == 0, r.stderr[-1500:]
    assert r.stdout.strip() == "ios=0 a='aa' b='bb' c='cc'", (
        'a namelist array was not read: ' + r.stdout.strip())


def test_a_namelist_array_expands_a_repeat_count(tmp_path):
    r = _run(tmp_path, r'''
    FILE* f = tmpfile();
    fputs("&funits\n  ftn = 3*'zz'\n/\n", f);
    rewind(f);
    f2c::arr<f2c::fstring<80>> ftn(3);
    f2c_i4 ios = -1;
    {
        f2c::namelist_read_builder b(f, "funits");
        b.add("ftn", ftn).iostat(ios);
    }
    printf("ios=%d a='%s' b='%s' c='%s'\n", (int)ios,
           ftn(1).substr(0, 2).c_str(), ftn(2).substr(0, 2).c_str(),
           ftn(3).substr(0, 2).c_str());
''')
    assert r.returncode == 0, r.stderr[-1500:]
    assert r.stdout.strip() == "ios=0 a='zz' b='zz' c='zz'", (
        'a repeat count did not expand: ' + r.stdout.strip())


def test_an_array_with_a_non_one_lower_bound_fills_from_its_first_element(
        tmp_path):
    """`dimension(11:21)` stores element 11 in slot 0 — the run fills from the
    array's OWN start, which is what the corpus's `ftn(11)` reads back."""
    r = _run(tmp_path, r'''
    FILE* f = tmpfile();
    fputs("&funits\n  ftn = 'first','second'\n/\n", f);
    rewind(f);
    f2c::arr<f2c::fstring<80>> ftn(2);
    ftn.set_lbound(0, 11);
    f2c_i4 ios = -1;
    {
        f2c::namelist_read_builder b(f, "funits");
        b.add("ftn", ftn).iostat(ios);
    }
    printf("ios=%d e11='%s' e12='%s'\n", (int)ios,
           ftn(11).substr(0, 5).c_str(), ftn(12).substr(0, 6).c_str());
''')
    assert r.returncode == 0, r.stderr[-1500:]
    assert r.stdout.strip() == "ios=0 e11='first' e12='second'", (
        'a lower-bounded array did not fill from its first element: '
        + r.stdout.strip())


def test_a_subscripted_element_fills_the_element_it_names(tmp_path):
    """The corpus's own spelling: one SUBSCRIPTED element per line.

    `nastran.nml` writes `ftn(11) = 'NONE'` through `ftn(21)`, not a run, so
    this is the spelling the corpus depends on.  The subscript is a FORTRAN
    index: with `set_lbound(0, 11)`, `ftn(11)` is slot 0.
    """
    r = _run(tmp_path, r'''
    FILE* f = tmpfile();
    fputs("&funits\n"
          "  ftn(11) = 'NONE'\n"
          "  ftn(12) = 'scratch'\n"
          "  ftn(21) = 'out'\n"
          "/\n", f);
    rewind(f);
    f2c::arr<f2c::fstring<80>> ftn((21)-(11)+1);
    ftn.set_lbound(0, 11);
    f2c_i4 ios = -1;
    {
        f2c::namelist_read_builder b(f, "funits");
        b.add("ftn", ftn).iostat(ios);
    }
    printf("ios=%d e11='%s' e12='%s' e21='%s'\n", (int)ios,
           ftn(11).substr(0, 4).c_str(), ftn(12).substr(0, 7).c_str(),
           ftn(21).substr(0, 3).c_str());
''')
    assert r.returncode == 0, r.stderr[-1500:]
    assert r.stdout.strip() == "ios=0 e11='NONE' e12='scratch' e21='out'", (
        'a subscripted element did not fill the element it names: '
        + r.stdout.strip())


def test_the_reader_finds_its_group_by_name(tmp_path):
    """A builder reads its group from a stream that may hold others first.

    `nastran.f90` reads `memory`, `directories`,
    `funits` and `sdsnfiles` in deck order from one open unit, so the header
    must be matched by NAME — a reader that stops at the first `&` would
    return the wrong group's data (or none).
    """
    r = _run(tmp_path, r'''
    FILE* f = tmpfile();
    fputs("&memory\n  dbmem = 1\n/\n"
          "&funits\n  ftn(11) = 'later'\n/\n", f);
    rewind(f);
    f2c::arr<f2c::fstring<80>> ftn(1);
    ftn.set_lbound(0, 11);
    f2c_i4 ios = -1;
    {
        f2c::namelist_read_builder b(f, "funits");
        b.add("ftn", ftn).iostat(ios);
    }
    printf("ios=%d e11='%s'\n", (int)ios, ftn(11).substr(0, 5).c_str());
''')
    assert r.returncode == 0, r.stderr[-1500:]
    assert r.stdout.strip() == "ios=0 e11='later'", (
        'the reader did not find its group by name: ' + r.stdout.strip())


def test_a_scalar_is_read_with_blanks_around_the_equals(tmp_path):
    """The scalar spelling in the same deck — `dbmem = 12000000`.

    Blanks on both sides of `=` are what the deck writes, and a reader
    matching the literal `DBMEM=` reads neither of these.  `memory` failing
    matters more than the other groups: `nastran.f90`'s `case default` prints
    "Error reading the memory namelist." and STOPS.
    """
    r = _run(tmp_path, r'''
    FILE* f = tmpfile();
    fputs("&memory\n  dbmem = 12000000\n  ocmem =  2000000\n/\n", f);
    rewind(f);
    f2c_i4 dbmem = -1, ocmem = -1, ios = -9;
    {
        f2c::namelist_read_builder b(f, "memory");
        b.add("dbmem", dbmem).add("ocmem", ocmem).iostat(ios);
    }
    printf("ios=%d dbmem=%d ocmem=%d\n", (int)ios, (int)dbmem, (int)ocmem);
''')
    assert r.returncode == 0, r.stderr[-1500:]
    assert r.stdout.strip() == "ios=0 dbmem=12000000 ocmem=2000000", (
        'a scalar with blanks around `=` was not read: ' + r.stdout.strip())
