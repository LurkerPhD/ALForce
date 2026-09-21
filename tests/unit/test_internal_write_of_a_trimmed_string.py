"""An internal WRITE of a `trim(...)` result must write the STRING, not a pointer.

NASTRAN-95 builds its SOF file names with an internal WRITE into a COMMON
CHARACTER array:

    write (sdsn(ids), '(A,".sof",I1)') trim(basename), ids

`f2c::trim` returns `std::string`, and `sprintf_builder::operator,` had A-format
arms for `const char*`, `char` and `fstring<N>` — but none for `std::string`,
so the value reached the final `snprintf(spec, val)` where `%s` wants a
`const char*`.  The field printed a garbage pointer:

    write (sdsn(1), '(A,".sof",I1)') trim("d02022a"), 1
      ->  "<?junk?>.sof1"        (expected "d02022a.sof1")

Every internals-WRITE-built filename was corrupted that way, so NASTRAN opened
`<?junk?>.sof1` for its SOF units.  Unit 90's file therefore did not exist and
the direct READ failed out of bounds:

    , ERROR ENCOUNTERED IN DSREAD, UNIT= 90 RECORD= 1 STATUS= 5002
     DSNAME=<blank>

which replaced the golden's SOF status report and failed the whole D02 restart
chain (13 tests).
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
RUNTIME = REPO / 'src'


def _run(tmp_path: Path, body: str) -> subprocess.CompletedProcess:
    """Compile and RUN a probe against the real runtime headers."""
    cxx = shutil.which('c++') or shutil.which('g++')
    if cxx is None:
        pytest.skip('a C++ compiler is required')
    src = tmp_path / 'probe.cpp'
    src.write_text(
        '#include "runtime/common.h"\n'
        '#include "runtime/write.h"\n'
        '#include <cstdio>\n'
        'int main() {\n' + body + '  return 0;\n}\n')
    exe = tmp_path / 'probe'
    build = subprocess.run(
        [cxx, '-std=c++17', '-w', f'-I{RUNTIME}', str(src), '-o', str(exe)],
        capture_output=True, text=True, timeout=300)
    if build.returncode != 0:
        pytest.fail('probe did not compile:\n' + build.stderr[-1500:])
    return subprocess.run([str(exe)], capture_output=True, text=True, timeout=120)


def test_internal_write_of_trim_result_is_the_string(tmp_path):
    """The exact shape NASTRAN-95 uses to name its SOF files."""
    r = _run(tmp_path, r'''
    f2c::fstring<80> s;
    f2c::fstring<80> base = "d02022a";
    f2c::sprintf(s, "(A,\".sof\",I1)"), f2c::trim(base), 1;
    printf("[%s]\n", std::string(s.data(), 12).c_str());
''')
    assert r.returncode == 0, r.stderr[-1500:]
    assert r.stdout.strip() == "[d02022a.sof1]", (
        'an internal WRITE of trim(...) wrote the wrong bytes: '
        + r.stdout.strip())
