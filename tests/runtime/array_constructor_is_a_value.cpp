// ═══════════════════════════════════════════════════════════════
// An ARRAY CONSTRUCTOR's ac-value-list as a C++ value (tests/runtime/ —
// exit status is the verdict)
//
// F2018 R769/R770: an array constructor denotes an ARRAY, and its
// ac-value-list is SCALAR values and ac-implied-dos (R771) concatenated in
// the order written.  The generated C++ has to name that array as a VALUE —
// it stands on the right of an assignment, in an argument list, in a
// comparison — and a braced-init-list cannot: it is not an expression and is
// legal only where the surrounding construct supplies the type.  So the
// constructor materialises, and this file pins what the materialisation must
// mean.
//
// The three properties a native compiler fixes and that a plausible-looking
// implementation can get wrong:
//
//   * ORDER AND LENGTH of a MIXED list (scalars around a generator):
//     ``[3.0, (f(k), k=1,m), 17.0]`` is an m+2-element array, scalars first.
//   * the generator's OWN walk: a descending ``I=5,1,-1`` yields 5,4,3,2,1 —
//     an ascending-only loop would leave the list short, not wrong.
//   * the ELEMENT CONVERSION: each ac-value converts to the constructor's
//     element type, which for CHARACTER is the container's own assignment
//     (``fstring_dyn`` has no converting constructor), so a dyn-length
//     element takes the value and its length from the piece.
//
// ``f2c::ac_values<T>(std::make_tuple(...))`` is the spelling lowering emits
// for such a list; ``f2c::array<T, 1>({...})`` is the one it emits for a list
// of scalars.  Both are exercised, because the two must denote the same
// array.
// ═══════════════════════════════════════════════════════════════
#include "runtime/common.h"
#include "check.h"

#include <cstdio>
#include <tuple>

int main() {
    // ── Scalars around a generator: length and order ─────────────
    {
        const f2c_i4 m = 2;
        f2c::arr<f2c_r4, 1> a = f2c::ac_values<f2c_r4>(std::make_tuple(
            f2c_r4(3.0f),
            f2c::ido(1, m, [=](f2c_i4 k) { return f2c_r4(10.0f * k); }),
            f2c_r4(17.0f)));
        CHECK(a.capacity() == 4);  // mixed list length = 1 + m + 1
        CHECK(a.data()[0] == 3.0f);  // leading scalar first
        CHECK(a.data()[1] == 10.0f);  // generator 1st value
        CHECK(a.data()[2] == 20.0f);  // generator 2nd value
        CHECK(a.data()[3] == 17.0f);  // trailing scalar last
    }

    // ── A descending generator walks DOWN ────────────────────────
    {
        f2c::arr<f2c_i4, 1> a = f2c::ac_values<f2c_i4>(std::make_tuple(
            f2c::ido(5, 1, -1, [=](f2c_i4 i) { return i; })));
        CHECK(a.capacity() == 5);  // descending trip count
        for (f2c_i4 i = 0; i < 5; ++i)
            CHECK(a.data()[i] == 5 - i);  // descending order 5,4,3,2,1
    }

    // ── Nested generators flatten into the one array ─────────────
    {
        f2c::arr<f2c_i4, 1> a = f2c::ac_values<f2c_i4>(std::make_tuple(
            f2c_i4(0),
            f2c::ido(1, 2, [=](f2c_i4 i) {
                return f2c::ido(1, 3, [=](f2c_i4 j) { return 10 * i + j; });
            })));
        CHECK(a.capacity() == 7);  // 1 + 2*3 flattened
        // flattened in write order
        CHECK(a.data()[0] == 0 && a.data()[1] == 11 && a.data()[6] == 23);
    }

    // ── The element type converts each piece ─────────────────────
    // Fortran converts every ac-value to the constructor's element type
    // (F2018 7.4.4.2), so an INTEGER piece in a REAL list is a REAL element
    // — and a list whose pieces are already the element type must come out
    // byte-for-byte the same as the braced spelling of the same values.
    {
        f2c::arr<f2c_r4, 1> a = f2c::ac_values<f2c_r4>(std::make_tuple(
            f2c_i4(1), f2c_r4(2.5f), f2c_i8(3)));
        CHECK(a.capacity() == 3);
        CHECK(a.data()[0] == 1.0f);
        CHECK(a.data()[1] == 2.5f);
        CHECK(a.data()[2] == 3.0f);
    }

    // ── A whole-array assignment CONVERTS ────────────────────────
    // Fortran intrinsic assignment converts element by element
    // (F2018 10.2.1.3): ``real, allocatable :: x(:); x = [1, 2, 3]`` stores
    // the INTEGER constructor's values into a REAL array.  The descriptor's
    // whole-array route must read the OPERAND's element type and convert at
    // the store, not require the operand to already be the target's type —
    // which is what a materialized constructor makes visible.
    {
        f2c::fortran_array<f2c_r4, 1> x;
        x = f2c::arr<f2c_i4, 1>({1, 2, 3});
        CHECK(x.size() == 3);
        CHECK(x.base()[0] == 1.0f && x.base()[1] == 2.0f && x.base()[2] == 3.0f);
    }

    // ── The same array as the braced-list spelling ───────────────
    // A scalar-only ac-value-list is what ``array<T,1>({...})`` denotes, and
    // the two spellings must agree element for element.
    {
        f2c::arr<f2c_i4, 1> braced = f2c::array<f2c_i4, 1>({7, 8, 9});
        f2c::arr<f2c_i4, 1> walked = f2c::ac_values<f2c_i4>(std::make_tuple(
            f2c_i4(7), f2c_i4(8), f2c_i4(9)));
        CHECK(braced.capacity() == walked.capacity());  // same length
        for (int i = 0; i < braced.capacity(); ++i)
            CHECK(braced.data()[i] == walked.data()[i]);  // same element
    }

    return rt_check::done();
}
