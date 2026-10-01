"""The runtime's own I/O error must exit with the NATIVE runtime's status.

``f2c::runtime_error`` is the diagnostic a READ/WRITE with no END=/ERR=/
IOSTAT= produces when it cannot be satisfied -- distinct from ``f2c::stop``
(a STOP statement, exit 0) and ``fortran_error_stop`` (SIGABRT).  Its exit
status is not a property of Fortran; it is the property of whichever native
runtime the converted program is being compared against, and the two differ:

    gfortran:  Fortran runtime error: End of file     exit 2
    ifort:                                            exit 24

Both measured, stable across i4/i8.  The runtime exited 2 under BOTH, so the
generated program disagreed with the ifort reference it is diffed against --
found as an e2e mismatch on ``unhandled_eof_terminates.f``, whose marker
declared the status (LAPACK's cget36/cget38 shape relies on this termination:
the pre-fix runtime returned iostat = -1 instead and the loop wrote 2.5 GB).

**No Fortran fixture can pin this.**  A fixture is built by both compilers and
the harness compares its declared status ZERO / NON-ZERO precisely because
the literal is compiler-specific -- so the exact number is invisible to every
e2e case by construction.  The branch is also unreachable from any corpus
call site.  The only way to hold the contract is to compile this one header
branch each way and observe the status, which is what this file does.

Each branch is compiled and RUN; the assertion is the observed exit status,
not the presence of a line of source.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# No Fortran conversion is involved: this is the runtime header alone, built
# twice with and without the gfortran define so each arm of the #if runs.
# common.h comes first because the generated code always includes it first --
# stop.h relies on it for <cstring> rather than including it itself.
_PROG = """\
#include "runtime/common.h"
#include "runtime/stop.h"
int main() {
    f2c::runtime_error("End of file");
    return 0;   // unreachable -- runtime_error is [[noreturn]]
}
"""

# The status each native runtime reports for the same failed I/O.
_EXPECTED = {
    "gfortran": 2,      # -DF2C_COMPILER_GFORTRAN
    "ifort": 24,        # no define -- the branch ifort builds take
}


def _run_with(define: str | None, tmp_path: Path) -> int:
    cpp = tmp_path / "re.cpp"
    cpp.write_text(_PROG)
    exe = tmp_path / f"re_{define or 'ifort'}"
    args = ["g++", "-std=c++17", "-I", str(ROOT / "src")]
    if define:
        args.append(f"-D{define}")
    args += [str(cpp), "-o", str(exe)]
    r = subprocess.run(args, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, f"the runtime did not compile:\n{r.stderr[:1500]}"
    return subprocess.run([str(exe)], capture_output=True, text=True,
                          timeout=300).returncode


@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
@pytest.mark.parametrize("arm", sorted(_EXPECTED))
def test_the_status_matches_the_native_runtime(arm: str, tmp_path):
    """Each branch must exit with the status its native runtime uses.

    Red before the fix in the *ifort* arm: the runtime exited 2 there, which
    is the status of the other runtime.
    """
    define = "F2C_COMPILER_GFORTRAN" if arm == "gfortran" else None
    got = _run_with(define, tmp_path)
    assert got == _EXPECTED[arm], (
        f"the {arm} arm of f2c::runtime_error exited {got}, but {arm} itself "
        f"reports a failed I/O with {_EXPECTED[arm]}.  The generated program "
        "is diffed against that runtime's build, so its status must match.")


@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_the_two_arms_do_not_share_one_status(tmp_path):
    """The two branches must not collapse to one number.

    Guards the shape that produced the bug: a single ``std::exit`` reached by
    both arms.  Written as a comparison rather than a second literal so it
    stays meaningful if a runtime's status is ever re-measured.
    """
    gf = _run_with("F2C_COMPILER_GFORTRAN", tmp_path)
    ifo = _run_with(None, tmp_path)
    assert gf != ifo, (
        f"both arms exited {gf} -- the status is compiler-specific and the "
        "two branches must not share one value")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
