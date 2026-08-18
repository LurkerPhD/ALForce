"""Unit tests for the native-Fortran array descriptor ABI.

``f2c::fortran_array`` (``src/runtime/fortran_descriptor.h``) is the
byte-for-byte mirror of the gfortran/ifort descriptor dope vector.  Its
``_resize_impl`` must reproduce exactly what the native compiler's own
ALLOCATE produces, or a mixed build silently reads/writes the wrong memory
(AGENTS.md invariant 3 — memory-layout consistency; the audit's
``fortran_descriptor.h:268-273`` gfortran ``offset=-(total-1)`` fix).  These
tests compile a small program against the real runtime header with g++ and
assert the produced descriptor fields.
"""

import os
import shutil
import subprocess
import tempfile

import pytest


SRC_DIR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "src"))
GXX = shutil.which("g++")

pytestmark = pytest.mark.skipif(GXX is None, reason="g++ not available")


def _compile_and_run(source: str) -> str:
    """Compile *source* against the runtime headers and return its stdout."""
    with tempfile.TemporaryDirectory() as td:
        cpp = os.path.join(td, "t.cpp")
        exe = os.path.join(td, "t")
        with open(cpp, "w") as f:
            f.write(source)
        subprocess.run(
            [GXX, "-std=c++17", "-I", SRC_DIR, cpp, "-o", exe],
            check=True, capture_output=True, text=True)
        return subprocess.run(
            [exe], check=True, capture_output=True, text=True).stdout


def test_gfortran_offset_negative_total_minus_one():
    """gfortran: ALLOCATE(g(2,2)) sets offset = -(total-1) = -3."""
    out = _compile_and_run(r'''
#define F2C_COMPILER_GFORTRAN
#define F2C_ABI_GFORTRAN
#include "runtime/common.h"
#include "runtime/fortran_descriptor.h"
#include <cstdio>
int main() {
    f2c::fortran_array<f2c_real, 2> g;
    g.resize(2, 2);
    std::printf("offset=%td size=%td\n", g.offset, g.size());
    g(1, 1) = 10;
    g(2, 2) = 40;
    std::printf("base0=%d base3=%d\n", (int)g.base()[0], (int)g.base()[3]);
    return 0;
}
''')
    assert "offset=-3 size=4" in out, out
    # 1-based column-major writes land at the flat offsets the native
    # reader computes as data[offset + flat] (the +1/-1 pair cancels).
    assert "base0=10 base3=40" in out, out


def test_ifort_base_addr_and_flags():
    """ifort: ALLOCATE sets base_addr and the allocated flags marker."""
    out = _compile_and_run(r'''
#define F2C_COMPILER_IFORT
#define F2C_ABI_IFORT
#include "runtime/common.h"
#include "runtime/fortran_descriptor.h"
#include <cstdio>
int main() {
    f2c::fortran_array<f2c_real, 2> g;
    g.resize(2, 2);
    std::printf("flags=%td rank=%td size=%td\n",
                g._flags, g._rank, g.size());
    g(1, 1) = 10;
    std::printf("base0=%d\n", (int)g.base()[0]);
    return 0;
}
''')
    assert "flags=1073741957 rank=2 size=4" in out, out  # 0x40000085
    assert "base0=10" in out, out
