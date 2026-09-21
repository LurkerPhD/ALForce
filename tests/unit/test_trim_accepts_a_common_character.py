"""`TRIM` must accept a CHARACTER that lives in a COMMON block.

Template argument deduction does not consider user-defined implicit
conversions, so `f2c::trim(x)` where `x` is a `common_ref<fstring<N>>` cannot
match the `fstring<N>` overload — the argument never gets converted.

NASTRAN-95's `mds/nastran.f90` does exactly that, building its scratch-file
names from two COMMON CHARACTER variables:

    CHARACTER*72  RFDIRCTY, DIRCTY
    COMMON /DSNAME/ ...
    rfdir = trim(nastran_home) // pthsep // trim(rfdircty)

    nastran.cpp:314: error: no matching function for call to
        'trim(f2c::common_ref<f2c::fstring<72> >&)'

`INDEX` already carries this forwarder (`src/runtime/common.h`), with a
comment saying why; `TRIM` was simply missed.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
RUNTIME = REPO / 'src'


def _compile(tmp_path: Path, body: str) -> subprocess.CompletedProcess:
    cxx = shutil.which('c++') or shutil.which('g++')
    if cxx is None:
        pytest.skip('a C++ compiler is required')
    src = tmp_path / 'probe.cpp'
    src.write_text(
        '#include "runtime/common.h"\n'
        'namespace f2c_common { extern "C" { char blk_[128]; } }\n'
        'int main() {\n' + body + '  return 0;\n}\n')
    return subprocess.run(
        [cxx, '-std=c++17', '-fsyntax-only', '-w', f'-I{RUNTIME}', str(src)],
        capture_output=True, text=True, timeout=300)


def test_trim_accepts_a_common_character(tmp_path):
    """The shape NASTRAN-95 emits: TRIM on a COMMON CHARACTER member."""
    r = _compile(tmp_path, '''
    f2c::common_ref<f2c::fstring<72>> c = {};
    f2c_common::blk_;
    c._bind(f2c_common::blk_, *new int(0));
    std::string s = f2c::trim(c);
    (void)s;
''')
    assert r.returncode == 0, (
        'trim() does not accept a COMMON CHARACTER:\n' + r.stderr[-1200:])


def test_trim_still_accepts_a_plain_character(tmp_path):
    """The other side: the non-COMMON overload must keep working."""
    r = _compile(tmp_path, '''
    f2c::fstring<8> s = "AB      ";
    std::string t = f2c::trim(s);
    (void)t;
''')
    assert r.returncode == 0, r.stderr[-1200:]


def test_open_file_accepts_what_trim_returns(tmp_path):
    """`open(unit=n, file=trim(name))` — TRIM's result must reach `file()`.

    Another ordinary corpus spelling (NASTRAN-95's `nastran.f90` opens eight
    units this way).  `f2c::trim` returns `std::string`, and `open_builder`
    had `file()` overloads for `const char*`, `fstring<N>` and
    `fstring_view` — none of which a `std::string` converts to:

        nastran.cpp:385: error: no matching function for call to
            'f2c::open_builder::file(std::string)'
    """
    r = _compile(tmp_path, '''
    f2c::fstring<8> nm = "OUT.TXT ";
    f2c::open(10).file(f2c::trim(nm)).status("UNKNOWN");
''')
    assert r.returncode == 0, (
        'open(...).file(trim(...)) did not compile:\n' + r.stderr[-1200:])
