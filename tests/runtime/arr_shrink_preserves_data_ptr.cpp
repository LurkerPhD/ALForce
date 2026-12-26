// Runtime contract probe: f2c::arr backing storage must not move on shrink.
//
// `arr` hands out raw `_p` and view pointers into its own buffer; reallocating
// when resizing to a smaller element count invalidates live pointers and causes
// heap corruption.  Both the inline small-buffer path and the heap path must
// preserve `data()` identity when shrinking or calling `shrink_to_fit()`.
#include "runtime/common.h"
#include "check.h"

#include <array>

int main() {
    // 1. 1D inline small-buffer path: grow within inline capacity, then shrink.
    {
        f2c::arr<f2c_i4, 1> a(8);
        for (int i = 1; i <= 8; ++i) a(i) = i * 10;
        const f2c_i4* orig = a.data();
        CHECK_EQ(a.resize(4), 0);
        CHECK(a.data() == orig);
        CHECK_EQ(a.size(), 4);
        CHECK_EQ(a(1), 10);
        CHECK_EQ(a(4), 40);
        a.shrink_to_fit();
        CHECK(a.data() == orig);
    }

    // 2. 1D heap path (> inline threshold): shrink must keep heap pointer.
    {
        f2c::arr<f2c_r8, 1> b(256);
        for (int i = 1; i <= 256; ++i) b(i) = static_cast<f2c_r8>(i);
        const f2c_r8* orig = b.data();
        CHECK_EQ(b.resize(64), 0);
        CHECK(b.data() == orig);
        CHECK_EQ(b.size(), 64);
        CHECK_EQ(b(1), 1.0);
        CHECK_EQ(b(64), 64.0);
        CHECK_EQ(b.resize(8), 0);
        CHECK(b.data() == orig);
        b.shrink_to_fit();
        CHECK(b.data() == orig);
    }

    // 3. 2D multi-dim resize path: shrink must preserve backing buffer address.
    {
        f2c::arr<f2c_i8, 2> m(std::array<int, 2>{16, 16});
        m(1, 1) = 42;
        const f2c_i8* orig = m.data();
        CHECK_EQ(m.resize(4, 4), 0);
        CHECK(m.data() == orig);
        CHECK_EQ(m.size(), 16);
        CHECK_EQ(m(1, 1), 42);
    }

    // 4. 1D bool array (_bool_buffer): shrink and regrow within capacity must preserve data().
    {
        f2c::arr<bool, 1> flags(32);
        flags(1) = true;
        flags(8) = true;
        const bool* orig = flags.data();
        CHECK_EQ(flags.resize(8), 0);
        CHECK(flags.data() == orig);
        CHECK_EQ(flags.size(), 8);
        CHECK_EQ(flags(1), true);
        CHECK_EQ(flags(8), true);
        CHECK_EQ(flags.resize(16), 0);
        CHECK(flags.data() == orig);
        CHECK_EQ(flags(1), true);
        CHECK_EQ(flags(12), false);
    }

    return rt_check::done();
}
