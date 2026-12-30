// Regression test for cross-type scalar broadcast assignment into non-owning
// array views (arr<T, N> view, dyn_view<T, R>, farrs_view<T, Ext>).
//
// In arr<T, N>::operator=(U val), passing `val` directly to
// `alias_store(_view_ptr + i, val)` deduced alias_store<U> instead of
// alias_store<T>, copying sizeof(U) raw bytes of U into each T element:
//   - dyn_view<f2c_c16, 2> = 0 (int -> 4 bytes) corrupted only low 4 bytes of
//     .r and left high 4 bytes + .i untouched (Wannier90 sitesym.F90 u = 0);
//   - dyn_view<f2c_c16, 1> = 0.0 (double -> 8 bytes) zeroed .r and left .i
//     untouched (Wannier90 postw90/berry.F90 shc_k_freq = 0.0);
//   - dyn_view<f2c_r4, 1> = 0.0 (double -> 8 bytes) overflowed past 4-byte
//     elements into neighbors / trailing memory.
#include <cassert>
#include <cmath>
#include <cstdio>
#include "runtime/common.h"

int main() {
    // 1. dyn_view<f2c_c16, 2> = 0 (int -> f2c_c16)
    {
        f2c_c16 buf[4] = {
            f2c_c16{1.25, -2.5}, f2c_c16{3.5, 4.75},
            f2c_c16{-5.0, 6.125}, f2c_c16{9.0, -7.25}
        };
        auto u = f2c::view<f2c_c16>(buf, 2, 2);
        u = 0;
        for (int i = 0; i < 4; ++i) {
            assert(buf[i].r == 0.0 && buf[i].i == 0.0);
        }
        u = 3;
        for (int i = 0; i < 4; ++i) {
            assert(buf[i].r == 3.0 && buf[i].i == 0.0);
        }
    }

    // 2. dyn_view<f2c_c16, 1> = 0.0 (double -> f2c_c16)
    {
        f2c_c16 buf[3] = {
            f2c_c16{1.5, 2.5}, f2c_c16{-3.5, 4.5}, f2c_c16{5.5, -6.5}
        };
        auto shc = f2c::view<f2c_c16>(buf, 3);
        shc = 0.0;
        for (int i = 0; i < 3; ++i) {
            assert(buf[i].r == 0.0 && buf[i].i == 0.0);
        }
        shc = 2.25;
        for (int i = 0; i < 3; ++i) {
            assert(buf[i].r == 2.25 && buf[i].i == 0.0);
        }
    }

    // 3. dyn_view<f2c_r8, 1> = int (4-byte int -> 8-byte double)
    {
        f2c_r8 buf[4] = {9.0, -12.5, 100.25, 1.0e5};
        auto v = f2c::view<f2c_r8>(buf, 4);
        v = 0;
        for (int i = 0; i < 4; ++i) {
            assert(buf[i] == 0.0);
        }
        v = 7;
        for (int i = 0; i < 4; ++i) {
            assert(buf[i] == 7.0);
        }
    }

    // 4. dyn_view<f2c_r4, 1> = double (8-byte double -> 4-byte float, guard sentinel)
    {
        f2c_r4 buf[5] = {1.0f, 2.0f, 3.0f, 4.0f, 99.5f};
        auto v = f2c::view<f2c_r4>(buf, 4);
        v = 2.5;
        for (int i = 0; i < 4; ++i) {
            assert(buf[i] == 2.5f);
        }
        assert(buf[4] == 99.5f);
    }

    // 5. Direct arr<T, N> non-owning view & farrs_view
    {
        f2c_c16 buf[4] = {
            f2c_c16{9.0, 9.0}, f2c_c16{8.0, 8.0},
            f2c_c16{7.0, 7.0}, f2c_c16{6.0, 6.0}
        };
        f2c::arr<f2c_c16, 2> av(buf, std::array<int, 2>{2, 2});
        av = 0;
        for (int i = 0; i < 4; ++i) {
            assert(buf[i].r == 0.0 && buf[i].i == 0.0);
        }

        buf[0] = f2c_c16{4.0, 5.0};
        buf[3] = f2c_c16{-2.0, 3.0};
        f2c::farrs_view<f2c_c16, 4, 1> fv(buf);
        fv = 0.0;
        for (int i = 0; i < 4; ++i) {
            assert(buf[i].r == 0.0 && buf[i].i == 0.0);
        }
    }

    // 6. Scalar broadcast from common_ref<U> into view<T>
    {
        int raw_i = 5;
        f2c::common_ref<int> ci(&raw_i);
        f2c_c16 buf[2] = {f2c_c16{1.0, 2.0}, f2c_c16{3.0, 4.0}};
        auto v = f2c::view<f2c_c16>(buf, 2);
        v = ci;
        for (int i = 0; i < 2; ++i) {
            assert(buf[i].r == 5.0 && buf[i].i == 0.0);
        }
    }

    std::puts("PASS");
    return 0;
}
