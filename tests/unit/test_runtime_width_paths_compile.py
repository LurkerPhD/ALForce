"""Compile the runtime paths the generator emits at BOTH widths.

The flag-dependent type aliases were replaced by explicit widths
(f2c_i4/f2c_i8, f2c_r4/f2c_r8, ...) so generated code names its width.  Two
consequences for the runtime, and neither shows up at the default width:

  * a helper returning Fortran's DEFAULT kind (LEN, NINT, FLOOR, ICHAR,
    INDEX, ...) must take the result type as a template parameter, because
    8 bytes under -i8 is a different object;
  * a COMMON member arrives as ``common_ref<T>``, through which template
    deduction cannot see — every intrinsic taking one needs an unwrapping
    forwarder, and its OTHER operand may be a plain literal (an int), not T.

Both were real bugs this session (`ishft(common_ref<f2c_i8>&, int)` had no
candidate; `LEN` wrote 4 bytes into an 8-byte target).  Neither is caught by
any behavioural test that runs only at the default width, so this compiles a
program that instantiates them, at both widths.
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

# Instantiates, for width W: every default-kind inquiry with an explicit
# result type, and every bit intrinsic through a common_ref whose second
# operand is a plain int literal.
_BODY = r'''
    f2c::fstring<8> s; s = "AB CD   ";
    // A COMMON member is bound to block storage at base+offset (that is what
    // F2C_COMMON does), not constructed from a value.
    alignas(64) char block[256] = {};
    int off = 0;
    COMMONINT ci;  ci._bind(block, off);
    COMMONCHAR cc; cc._bind(block, off);
    ci = 7;
    cc = "HELLO   ";

    W a1 = f2c::len<W>(s);
    W a2 = f2c::len_trim<W>(s);
    W a3 = f2c::ichar<W>('A');
    W a4 = f2c::index<W>(s, "CD");
    W a5 = f2c::index<W>(cc, "LL");
    W a6 = f2c::nint<W>(2.7);
    W a7 = f2c::floor<W>(2.7);
    W a8 = f2c::ceiling<W>(2.7);

    // The bit family must be instantiable with the width named explicitly —
    // that is what makes ISHFT(1,31) a 64-bit shift under -i8 rather than a
    // signed 32-bit overflow.
    W s1 = f2c::ishft<W>(W(1), 31);
    W s2 = f2c::bit_iand<W>(W(7), W(3));
    W s3 = f2c::bit_ior<W>(W(1), W(2));
    W s4 = f2c::bit_ieor<W>(W(3), W(1));
    W s5 = f2c::bit_and<W>(W(6), W(3));
    W s6 = f2c::bit_or<W>(W(4), W(1));
    W s7 = f2c::bit_xor<W>(W(5), W(1));
    W s8 = f2c::bit_not<W>(W(0));

    W b1 = f2c::ishft(ci, 2);
    W b2 = f2c::bit_not(ci);
    W b3 = f2c::bit_and(ci, 3);
    W b4 = f2c::bit_or(ci, 3);
    W b5 = f2c::bit_xor(ci, 3);
    W b6 = f2c::bit_iand(ci, 3);
    W b7 = f2c::bit_ior(ci, 3);
    W b8 = f2c::bit_ieor(ci, 3);
    W b9 = f2c::ibclr(ci, 1);
    W b10 = f2c::ibset(ci, 1);
    f2c_l4 b11 = f2c::btest(ci, 1);

    W total = a1 + a2 + a3 + a4 + a5 + a6 + a7 + a8
            + s1 + s2 + s3 + s4 + s5 + s6 + s7 + s8
            + b1 + b2 + b3 + b4 + b5 + b6 + b7 + b8 + b9 + b10 + W(b11);
'''


def _compile_body(width_macro: str, typedef: str) -> None:
    """Compile the instantiation body for one width (or fail the test)."""
    source = f'''
#include "runtime/common.h"
using COMMONINT = f2c::common_ref<{typedef}>;
using COMMONCHAR = f2c::common_ref<f2c::fstring<8>>;
int main() {{
    {width_macro}
{_BODY.replace("W", typedef)}
    return (int)(total != 0);
}}
'''
    with tempfile.TemporaryDirectory() as td:
        cpp = os.path.join(td, "t.cpp")
        with open(cpp, "w") as f:
            f.write(source)
        r = subprocess.run([GXX, "-std=c++17", "-I", SRC_DIR, "-fsyntax-only", cpp],
                           capture_output=True, text=True)
        assert r.returncode == 0, (
            "the runtime paths the generator emits must compile at this "
            f"width:\n{r.stderr[:2000]}")


def test_default_width_paths_compile():
    """At the default kinds: f2c_i4 / f2c_r4."""
    _compile_body("", "f2c_i4")


def test_eight_byte_width_paths_compile():
    """At the -i8 kinds: f2c_i8 / f2c_r8.

    This is the case that regressed repeatedly — the default width kept
    working, so only an explicit 8-byte instantiation proves the overload
    set is complete.
    """
    _compile_body("", "f2c_i8")


def test_parameter_renderer_resolves_the_placeholder_once():
    """A PARAMETER's bit-op name carries ONE width, from the declaration.

    The table entry carries ``{w}``; the PARAMETER renderer used to build its
    own ``f2c::bit_not<f2c_i4>`` on top, producing
    ``f2c::bit_not<f2c_i4><f2c_i4>`` (parameter_has_function).  The table is
    the single authority, so the renderer substitutes the placeholder — and
    returns None when it cannot, so an unresolved ``{w}`` never reaches the
    generated C++.
    """
    import sys
    if SRC_DIR not in sys.path:
        sys.path.insert(0, SRC_DIR)
    import src.cpp_ir  # noqa: F401  (type_mapping import order)
    from src.hir.nodes import HirFunctionCall, HirLiteral
    from src.param_expr import _resolve_call

    call = HirFunctionCall(name="NOT",
                           args=[HirLiteral(lit_type="INTEGER", value="0")])

    class _T:
        name = "f2c_i8"

    assert _resolve_call(call, {}, _T()) == "f2c::bit_not<f2c_i8>(0)"
    # No declaration type: refuse rather than emit an unresolved placeholder.
    assert _resolve_call(call, {}, None) is None
    # A NESTED helper needs the same declaration type threaded into the
    # argument, or the inner placeholder goes unresolved and the whole
    # constant is dropped (a67777 in parameter_has_function).
    inner = HirFunctionCall(name="ISHFT", args=[
        HirLiteral(lit_type="INTEGER", value="0"),
        HirLiteral(lit_type="INTEGER", value="1")])
    outer = HirFunctionCall(name="ISHFT", args=[
        inner, HirLiteral(lit_type="INTEGER", value="-1")])
    assert _resolve_call(outer, {}, _T()) == (
        "f2c::ishft<f2c_i8>(f2c::ishft<f2c_i8>(0, 1), -1)")
