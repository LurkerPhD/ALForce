"""The runtime's complex/logical operators must not be ambiguous.

Two shapes the generated code needs, both of which g++ rejects today:

1. Assigning an INTEGER to a complex.  ``f2c_c16`` declares exactly two
   assignment operators — ``operator=(f2c_r8)`` and ``operator=(int)`` — so an
   integer of any other width needs a conversion for BOTH and the two are
   equally ranked:

       zblat3_64.cpp:5281: error: ambiguous overload for 'operator='
         (operand types are 'f2c_c16' and 'f2c_i8' {aka 'long int'})

   ``f2c_c8`` is worse: its three overloads (``f2c_r4``, ``f2c_r8``, ``int``)
   are ALL conversions from an integer, so it is ambiguous for every integer
   width including ``int`` itself.

2. ``||`` / ``&&`` between two different logical widths.  ``f2c_l8`` provides
   ``operator||(f2c_l8, f2c_l8)`` and ``operator||(f2c_l8, bool)``, so
   ``f2c_l8 || f2c_l4`` needs one conversion either way (``f2c_l4→f2c_l8`` or
   ``f2c_l4→bool``) and is ambiguous:

       zblat3_64.cpp:1300: error: ambiguous overload for 'operator||'
         (operand types are 'f2c_l8' and 'f2c_l4')

   Only the ILP64 (``_64``) variants hit this, which is where ``f2c_l8`` and
   ``f2c_l4`` meet in one expression.

These are RUNTIME behaviours, not parser ones, so the test compiles a small
translation unit against the shipped headers and CHECKS THE VALUES — an
overload added with the wrong conversion (e.g. ``operator=(long)`` that
truncates to int, or one that sets the imaginary part) would compile and be
wrong, which is the failure mode that matters for a numeric runtime.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
# ``common.h`` pulls its own includes in as ``"runtime/..."`` (that is how the
# generated code spells them), so the include root is the runtime's PARENT.
RUNTIME_INC = ROOT / "src"

# Written as the generated code writes it: plain C++ over the runtime types.
PROG = r"""
#include "runtime/common.h"
#include <cstdio>

int main() {
    // 1. Integer -> complex assignment, at every integer width.  Read the
    //    value back after EACH assignment — checking only the last one would
    //    pass for an overload that silently dropped the others.
    f2c_c16 z16 = f2c_c16(0.0, 0.0);
    f2c_c8  z8  = f2c_c8(0.0f, 0.0f);
    long   i8 = 7;
    int    i4 = 7;
    bool ok = true;
    z16 = i8;  ok = ok && z16.r == 7.0 && z16.i == 0.0;   // f2c_i8 (ILP64)
    z16 = i4;  ok = ok && z16.r == 7.0 && z16.i == 0.0;
    z16 = 0;   ok = ok && z16.r == 0.0 && z16.i == 0.0;   // zblat3_64.cpp:5306
    z16 = 9;   ok = ok && z16.r == 9.0 && z16.i == 0.0;
    z8  = i8;  ok = ok && z8.r == 7.0f && z8.i == 0.0f;
    z8  = i4;  ok = ok && z8.r == 7.0f && z8.i == 0.0f;
    z8  = 0;   ok = ok && z8.r == 0.0f && z8.i == 0.0f;
    z8  = 9;   ok = ok && z8.r == 9.0f && z8.i == 0.0f;

    // 2. Mixed-width logical OR.  F||F is FALSE, so it is asserted with !
    //    (an `ok &&= F||F` would make ok false for the right reason and the
    //    test would fail on a correct runtime).
    f2c_l8 a8 = f2c_l8(1);      // .TRUE.
    f2c_l4 a4 = f2c_l4(1);      // .TRUE.
    f2c_l4 f4 = f2c_l4(0);      // .FALSE.
    f2c_l8 f8 = f2c_l8(0);      // .FALSE.
    ok = ok
      && !bool(f8 || f4)        // F || F -> F
      &&  bool(a8 || f4)        // T || F -> T
      &&  bool(f8 || a4)        // F || T -> T
      &&  bool(a8 || a4)        // T || T -> T
      &&  bool(f4 || a8)        // both orders
      &&  bool(a4 || f8)
      && !bool(f8 && f4)        // F && F -> F
      &&  bool(a8 && a4);       // T && T -> T

    std::printf("%s\n", ok ? "OK" : "FAIL");
    return ok ? 0 : 1;
}
"""


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 300)
    return subprocess.run(cmd, **kw)


@pytest.mark.skipif(shutil.which("g++") is None, reason="g++ is required")
def test_integer_to_complex_and_mixed_logical_operators(tmp_path):
    """Both shapes must compile AND mean what Fortran means."""
    src = tmp_path / "rt.cpp"
    src.write_text(PROG)
    exe = tmp_path / "rt"
    r = _run(["g++", "-std=c++17", "-O1", "-I", str(RUNTIME_INC),
              "-o", str(exe), str(src)])
    assert r.returncode == 0, (
        "the runtime's integer->complex assignment and/or mixed-width "
        "logical operators are ambiguous (an equally-ranked conversion exists "
        "for each candidate overload):\n" + r.stderr[:2500])

    r = _run([str(exe)])
    assert r.stdout.strip() == "OK", (
        "compiled but computed the wrong value — assigning an integer to a "
        f"complex must set (n, 0) and OR must report true for either:\n"
        f"{r.stdout}{r.stderr}")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
