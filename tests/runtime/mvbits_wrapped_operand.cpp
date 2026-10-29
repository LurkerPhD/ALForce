// ═══════════════════════════════════════════════════════════════
// An intrinsic whose operand is a reference wrapper (tests/runtime/)
//
// A COMMON-block member is stored in the block's shared bytes, so the
// generated C++ names it through `common_ref<T>` rather than a plain scalar.
// `MVBITS` asks a TYPE question about its operands — it runs the bit copy
// through `std::make_unsigned<F>` / `std::make_unsigned<T>` — and that trait
// accepts only an integer type.  With the wrapper left unreduced the whole
// template was ill-formed:
//
//     error: invalid use of incomplete type
//            'class std::__make_unsigned_selector<f2c::common_ref<int>, ...>'
//
// NASTRAN-95's mis/ifp1.f, ifp1c.f, ifp1e.f, ifp1xy.f and ifp1pc.f call
// `MVBITS ( ..., K, L, JW(1), ...)` with the FROM operand in COMMON, and
// every one of those translation units failed to compile.
//
// The assertions check the BITS, not just that it compiles: a fix that
// accepted the wrapper but copied through the wrong width would pass a
// compile-only probe and still be wrong.
// ═══════════════════════════════════════════════════════════════
#include "runtime/common.h"
#include "check.h"

int main() {
    // The FROM operand behind a wrapper, as a COMMON member arrives.
    f2c_i4 from_val = 0x0000000F;          // low four bits set
    f2c::common_ref<f2c_i4> from = {};
    from._ptr = &from_val;

    f2c_i4 to = 0;
    // Copy 4 bits from position 0 of FROM to position 4 of TO.
    f2c::mvbits(from, f2c_i4{0}, f2c_i4{4}, to, f2c_i4{4});
    CHECK_EQ(to, 0x000000F0);

    // And a wrapper on the RECEIVING side.
    f2c_i4 to_val = 0;
    f2c::common_ref<f2c_i4> to_ref = {};
    to_ref._ptr = &to_val;
    f2c::mvbits(f2c_i4{0x0000000F}, f2c_i4{0}, f2c_i4{4}, to_ref, f2c_i4{8});
    CHECK_EQ(to_val, 0x00000F00);

    // Both sides wrapped at once.
    f2c_i4 dst_val = 0;
    f2c::common_ref<f2c_i4> dst = {};
    dst._ptr = &dst_val;
    f2c::mvbits(from, f2c_i4{0}, f2c_i4{4}, dst, f2c_i4{0});
    CHECK_EQ(dst_val, 0x0000000F);

    return rt_check::done();
}
