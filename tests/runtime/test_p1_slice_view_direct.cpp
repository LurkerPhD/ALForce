// Exhaustive correctness + fast-path/materialization verification for P1:
//   - slice_view 1D / 2D / 3D non-overlapping direct assign (_try_assign_direct)
//   - negative strides (1D/2D/3D, non-overlapping & in-place reversal)
//   - overlapping partial-shift RHS-first preservation (1D/2D/3D)
//   - strict self-assign skip vs overlapping same-start different-stride traps
//   - cross-type direct assign (r4 <- r8, r8 <- r4, i8 <- i4)
//   - fstring<0> char marker fallback & non-unit elem_span component fallback
//   - multi-dim fortran_array::_contig_fast_ok() fast vs strided/span indexing
//   - multi-dim slice_view::_ew_leaf() lazy fusion (2D/3D linear & non-linear,
//     overlap clash detection, to_arr() / to_arr_ranked() rank preservation)
//   - _reshape_rv contiguous memcpy fast path, non-contiguous fallback,
//     ORDER permutation, and cyclic PAD
//   - fstring<N> trivial default ctor vs value-init {} zero-fill
//
// Compiles & passes cleanly under BOTH g++ and clang++ with
// -std=c++17 -O2 -Wall -Wextra -Werror and under both F2C_ABI_GFORTRAN and
// F2C_ABI_IFORT.
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <new>
#include <string>
#include <type_traits>
#include <vector>

#include "runtime/common.h"
#include "runtime/array_intrinsics_v2.h"
#include "runtime/fortran_descriptor.h"
#include "check.h"

namespace {

using namespace f2c;

bool near_r8(double a, double b, double tol = 1e-12) {
    return std::fabs(a - b) <= tol;
}

bool near_r4(float a, float b, float tol = 1e-5f) {
    return std::fabs(a - b) <= tol;
}

// ── 1. 1D slice_view direct assign, negative strides, overlap & self-assign ──
void test_1d_slice_view_direct_and_overlap() {
    // Non-overlapping 1D unit-stride, strided, and negative-stride direct assign.
    fortran_array<f2c_r8, 1> src;
    fortran_array<f2c_r8, 1> dst;
    src.resize(12);
    dst.resize(12);
    for (int i = 1; i <= 12; ++i) {
        src(i) = static_cast<double>(i * 10);
        dst(i) = -1.0;
    }

    // Unit-stride non-overlapping: must take _try_assign_direct fast path.
    auto d1 = dst.slice(range{3, 7, 1});
    auto s1 = src.slice(range{2, 6, 1});
    CHECK(d1._try_assign_direct(s1));
    CHECK_EQ(dst(2), -1.0);
    for (int k = 0; k < 5; ++k) CHECK_EQ(dst(3 + k), static_cast<double>((2 + k) * 10));
    CHECK_EQ(dst(8), -1.0);

    // Positive non-unit stride -> different positive stride.
    dst = -2.0;
    auto d2 = dst.slice(range{2, 10, 2});  // indices 2,4,6,8,10
    auto s2 = src.slice(range{1, 12, 3});  // indices 1,4,7,10 (4 elems) -> min(5,4)=4
    CHECK(d2._try_assign_direct(s2));
    CHECK_EQ(dst(2), 10.0);
    CHECK_EQ(dst(4), 40.0);
    CHECK_EQ(dst(6), 70.0);
    CHECK_EQ(dst(8), 100.0);
    CHECK_EQ(dst(10), -2.0);
    CHECK_EQ(dst(3), -2.0);

    // Negative stride source & negative stride destination (non-overlapping).
    dst = 0.0;
    auto d_neg = dst.slice(range{10, 2, -2}); // 10,8,6,4,2
    auto s_neg = src.slice(range{9, 1, -2});  // 9,7,5,3,1 -> 90,70,50,30,10
    CHECK(d_neg._try_assign_direct(s_neg));
    CHECK_EQ(dst(10), 90.0);
    CHECK_EQ(dst(8), 70.0);
    CHECK_EQ(dst(6), 50.0);
    CHECK_EQ(dst(4), 30.0);
    CHECK_EQ(dst(2), 10.0);
    CHECK_EQ(dst(5), 0.0);

    // Empty slice direct assign is a no-op returning true.
    auto d_empty = dst.slice(range{6, 2, 1});
    auto s_empty = src.slice(range{6, 2, 1});
    CHECK(d_empty._try_assign_direct(s_empty));
    CHECK_EQ(dst(6), 50.0);

    // Strict self-assign (identical address, count, byte stride, and type).
    for (int i = 1; i <= 12; ++i) dst(i) = static_cast<double>(i * 3);
    auto self_unit = dst.slice(range{2, 8, 1});
    CHECK(self_unit._try_assign_direct(dst.slice(range{2, 8, 1})));
    auto self_strided = dst.slice(range{1, 11, 2});
    CHECK(self_strided._try_assign_direct(dst.slice(range{1, 11, 2})));
    auto self_neg = dst.slice(range{11, 1, -2});
    CHECK(self_neg._try_assign_direct(dst.slice(range{11, 1, -2})));
    for (int i = 1; i <= 12; ++i) CHECK_EQ(dst(i), static_cast<double>(i * 3));

    // Overlapping forward shift: dst(3:7) = dst(2:6).
    // _try_assign_direct MUST decline (return false); operator= must preserve RHS-first.
    for (int i = 1; i <= 10; ++i) dst(i) = static_cast<double>(i);
    CHECK(!dst.slice(range{3, 7, 1})._try_assign_direct(dst.slice(range{2, 6, 1})));
    dst.slice(range{3, 7, 1}) = dst.slice(range{2, 6, 1});
    const double want_fwd[10] = {1, 2, 2, 3, 4, 5, 6, 8, 9, 10};
    for (int i = 1; i <= 10; ++i) CHECK_EQ(dst(i), want_fwd[i - 1]);

    // Overlapping backward shift: dst(2:6) = dst(3:7).
    for (int i = 1; i <= 10; ++i) dst(i) = static_cast<double>(i);
    CHECK(!dst.slice(range{2, 6, 1})._try_assign_direct(dst.slice(range{3, 7, 1})));
    dst.slice(range{2, 6, 1}) = dst.slice(range{3, 7, 1});
    const double want_bwd[10] = {1, 3, 4, 5, 6, 7, 7, 8, 9, 10};
    for (int i = 1; i <= 10; ++i) CHECK_EQ(dst(i), want_bwd[i - 1]);

    // In-place reversal via negative stride: dst(1:6) = dst(6:1:-1).
    for (int i = 1; i <= 6; ++i) dst(i) = static_cast<double>(i * 10);
    CHECK(!dst.slice(range{1, 6, 1})._try_assign_direct(dst.slice(range{6, 1, -1})));
    dst.slice(range{1, 6, 1}) = dst.slice(range{6, 1, -1});
    for (int i = 1; i <= 6; ++i) CHECK_EQ(dst(i), static_cast<double>((7 - i) * 10));

    // Subtle trap: SAME start address (dp0 == sp0), DIFFERENT stride!
    // dst(1:9:2) = dst(1:5:1) MUST NOT trigger strict self-assign skip!
    for (int i = 1; i <= 10; ++i) dst(i) = static_cast<double>(i * 10);
    CHECK(!dst.slice(range{1, 9, 2})._try_assign_direct(dst.slice(range{1, 5, 1})));
    dst.slice(range{1, 9, 2}) = dst.slice(range{1, 5, 1});
    CHECK_EQ(dst(1), 10.0);
    CHECK_EQ(dst(2), 20.0);
    CHECK_EQ(dst(3), 20.0);
    CHECK_EQ(dst(4), 40.0);
    CHECK_EQ(dst(5), 30.0);
    CHECK_EQ(dst(6), 60.0);
    CHECK_EQ(dst(7), 40.0);
    CHECK_EQ(dst(8), 80.0);
    CHECK_EQ(dst(9), 50.0);

    // Subtle trap: SAME span [lo, hi] with opposite strided direction.
    for (int i = 1; i <= 9; ++i) dst(i) = static_cast<double>(i);
    CHECK(!dst.slice(range{9, 1, -2})._try_assign_direct(dst.slice(range{1, 9, 2})));
    dst.slice(range{9, 1, -2}) = dst.slice(range{1, 9, 2});
    CHECK_EQ(dst(1), 9.0);
    CHECK_EQ(dst(3), 7.0);
    CHECK_EQ(dst(5), 5.0);
    CHECK_EQ(dst(7), 3.0);
    CHECK_EQ(dst(9), 1.0);
    CHECK_EQ(dst(2), 2.0);
}

// ── 2. 2D and 3D slice_view direct assign, overlap, cross-parent-rank & scalar fill ──
void test_2d_3d_slice_view_direct_and_overlap() {
    // 2D non-overlapping sub-blocks (4x5 matrices, dim-0 contiguous column fast path).
    fortran_array<f2c_r8, 2> a, b;
    a.resize(4, 5);
    b.resize(4, 5);
    for (int j = 1; j <= 5; ++j) {
        for (int i = 1; i <= 4; ++i) {
            a(i, j) = static_cast<double>(i + 10 * j);
            b(i, j) = -99.0;
        }
    }

    auto db2 = b.slice(range{2, 4, 1}, range{1, 3, 1});
    auto sa2 = a.slice(range{1, 3, 1}, range{3, 5, 1});
    CHECK(db2._try_assign_direct(sa2));
    for (int j = 1; j <= 3; ++j) {
        for (int i = 1; i <= 3; ++i) {
            CHECK_EQ(b(i + 1, j), a(i, j + 2));
        }
        CHECK_EQ(b(1, j), -99.0);
    }
    CHECK_EQ(b(2, 4), -99.0);

    // 2D negative dim-1 stride (non-overlapping).
    b = 0.0;
    auto db2_neg = b.slice(range{1, 3, 1}, range{5, 3, -1});
    auto sa2_pos = a.slice(range{2, 4, 1}, range{1, 3, 1});
    CHECK(db2_neg._try_assign_direct(sa2_pos));
    for (int j = 0; j < 3; ++j) {
        for (int i = 0; i < 3; ++i) {
            CHECK_EQ(b(1 + i, 5 - j), a(2 + i, 1 + j));
        }
    }

    // 2D strict self-assign vs overlapping same-start different-dim1-stride trap.
    CHECK(a.slice(range{1, 3, 1}, range{2, 4, 1})
              ._try_assign_direct(a.slice(range{1, 3, 1}, range{2, 4, 1})));
    CHECK(!a.slice(range{1, 3, 1}, range{1, 5, 2})
               ._try_assign_direct(a.slice(range{1, 3, 1}, range{1, 3, 1})));

    // 2D overlapping column shift: a(1:3, 2:4) = a(1:3, 1:3) (RHS-first).
    fortran_array<f2c_r8, 2> m;
    m.resize(4, 4);
    for (int j = 1; j <= 4; ++j)
        for (int i = 1; i <= 4; ++i)
            m(i, j) = static_cast<double>(i + 10 * j);
    CHECK(!m.slice(range{1, 3, 1}, range{2, 4, 1})
               ._try_assign_direct(m.slice(range{1, 3, 1}, range{1, 3, 1})));
    m.slice(range{1, 3, 1}, range{2, 4, 1}) = m.slice(range{1, 3, 1}, range{1, 3, 1});
    for (int j = 2; j <= 4; ++j)
        for (int i = 1; i <= 3; ++i)
            CHECK_EQ(m(i, j), static_cast<double>(i + 10 * (j - 1)));
    CHECK_EQ(m(4, 2), 24.0);

    // 2D overlapping row shift: m(2:4, 1:3) = m(1:3, 1:3).
    for (int j = 1; j <= 4; ++j)
        for (int i = 1; i <= 4; ++i)
            m(i, j) = static_cast<double>(i + 10 * j);
    CHECK(!m.slice(range{2, 4, 1}, range{1, 3, 1})
               ._try_assign_direct(m.slice(range{1, 3, 1}, range{1, 3, 1})));
    m.slice(range{2, 4, 1}, range{1, 3, 1}) = m.slice(range{1, 3, 1}, range{1, 3, 1});
    for (int j = 1; j <= 3; ++j)
        for (int i = 2; i <= 4; ++i)
            CHECK_EQ(m(i, j), static_cast<double>((i - 1) + 10 * j));

    // 2D non-contiguous dim-0 (strided dim-0): Wave 3 handles disjoint strided
    // dim-0 directly without staging while keeping overlapping strided slices safe.
    b = -5.0;
    CHECK(b.slice(range{1, 3, 2}, range{1, 3, 1})
              ._try_assign_direct(a.slice(range{1, 3, 2}, range{1, 3, 1})));
    for (int j = 1; j <= 3; ++j) {
        CHECK_EQ(b(1, j), a(1, j));
        CHECK_EQ(b(3, j), a(3, j));
        CHECK_EQ(b(2, j), -5.0);
    }
    b = -5.0;
    b.slice(range{1, 3, 2}, range{1, 3, 1}) = a.slice(range{1, 3, 2}, range{1, 3, 1});
    for (int j = 1; j <= 3; ++j) {
        CHECK_EQ(b(1, j), a(1, j));
        CHECK_EQ(b(3, j), a(3, j));
        CHECK_EQ(b(2, j), -5.0);
    }

    // 2D scalar broadcast fill fast path.
    b.slice(range{2, 3, 1}, range{2, 4, 1}) = 42.5;
    for (int j = 2; j <= 4; ++j) {
        CHECK_EQ(b(2, j), 42.5);
        CHECK_EQ(b(3, j), 42.5);
        CHECK_EQ(b(4, j), -5.0);
    }

    // 3D non-overlapping sub-block direct assign, negative dim-2 stride,
    // strict self-assign, and overlapping shift.
    fortran_array<f2c_r8, 3> t_src, t_dst;
    t_src.resize(4, 4, 4);
    t_dst.resize(4, 4, 4);
    for (int k = 1; k <= 4; ++k)
        for (int j = 1; j <= 4; ++j)
            for (int i = 1; i <= 4; ++i) {
                t_src(i, j, k) = static_cast<double>(i + 10 * j + 100 * k);
                t_dst(i, j, k) = -7.0;
            }

    auto dt3 = t_dst.slice(range{2, 4, 1}, range{1, 3, 1}, range{2, 3, 1});
    auto st3 = t_src.slice(range{1, 3, 1}, range{2, 4, 1}, range{3, 4, 1});
    CHECK(dt3._try_assign_direct(st3));
    for (int k = 0; k < 2; ++k)
        for (int j = 0; j < 3; ++j)
            for (int i = 0; i < 3; ++i)
                CHECK_EQ(t_dst(2 + i, 1 + j, 2 + k), t_src(1 + i, 2 + j, 3 + k));
    CHECK_EQ(t_dst(1, 1, 2), -7.0);

    // 3D negative dim-2 stride direct assign.
    t_dst = 0.0;
    auto dt3_neg = t_dst.slice(range{1, 2, 1}, range{1, 2, 1}, range{4, 2, -1});
    auto st3_pos = t_src.slice(range{1, 2, 1}, range{1, 2, 1}, range{1, 3, 1});
    CHECK(dt3_neg._try_assign_direct(st3_pos));
    for (int k = 0; k < 3; ++k)
        for (int j = 1; j <= 2; ++j)
            for (int i = 1; i <= 2; ++i)
                CHECK_EQ(t_dst(i, j, 4 - k), t_src(i, j, 1 + k));

    // 3D strict self-assign vs overlapping shift along dim-2.
    CHECK(t_src.slice(range{1, 2, 1}, range{2, 3, 1}, range{1, 3, 1})
              ._try_assign_direct(t_src.slice(range{1, 2, 1}, range{2, 3, 1}, range{1, 3, 1})));
    CHECK(!t_src.slice(range{1, 2, 1}, range{1, 2, 1}, range{2, 3, 1})
               ._try_assign_direct(t_src.slice(range{1, 2, 1}, range{1, 2, 1}, range{1, 2, 1})));
    t_src.slice(range{1, 2, 1}, range{1, 2, 1}, range{2, 3, 1}) =
        t_src.slice(range{1, 2, 1}, range{1, 2, 1}, range{1, 2, 1});
    for (int k = 2; k <= 3; ++k)
        for (int j = 1; j <= 2; ++j)
            for (int i = 1; i <= 2; ++i)
                CHECK_EQ(t_src(i, j, k), static_cast<double>(i + 10 * j + 100 * (k - 1)));

    // 3D scalar fill fast path.
    t_dst.slice(range{1, 2, 1}, range{2, 3, 1}, range{1, 2, 1}) = 9.25;
    CHECK_EQ(t_dst(2, 3, 2), 9.25);
    CHECK_EQ(t_dst(3, 3, 2), 0.0);

    // Cross-parent-rank direct assign: 2D slice of 3D array <- 2D slice of 2D array,
    // and 1D row slice of 2D array <- 1D slice of 1D array.
    t_dst = -1.0;
    auto sl2_from_3d = t_dst.slice(range{1, 3, 1}, 2, range{2, 4, 1});
    auto sl2_from_2d = a.slice(range{1, 3, 1}, range{1, 3, 1});
    CHECK(sl2_from_3d._try_assign_direct(sl2_from_2d));
    for (int k = 0; k < 3; ++k)
        for (int i = 1; i <= 3; ++i)
            CHECK_EQ(t_dst(i, 2, 2 + k), a(i, 1 + k));

    fortran_array<f2c_r8, 1> v1;
    v1.resize(5);
    for (int i = 1; i <= 5; ++i) v1(i) = static_cast<double>(i * 100);
    auto row_sl = b.slice(2, range{1, 5, 1});
    CHECK(row_sl._try_assign_direct(v1.slice(range{1, 5, 1})));
    for (int j = 1; j <= 5; ++j) CHECK_EQ(b(2, j), static_cast<double>(j * 100));
}

// ── 3. Cross-type direct assign (r4 <- r8, r8 <- r4, i8 <- i4) ──
void test_cross_type_direct_assign() {
    fortran_array<f2c_r8, 1> r8_1d;
    fortran_array<f2c_r4, 1> r4_1d;
    r8_1d.resize(8);
    r4_1d.resize(8);
    for (int i = 1; i <= 8; ++i) {
        r8_1d(i) = static_cast<double>(i) * 1.25 + 0.125;
        r4_1d(i) = -1.0f;
    }

    // 1D contiguous r4 <- r8.
    CHECK(r4_1d.slice(range{2, 6, 1})._try_assign_direct(r8_1d.slice(range{1, 5, 1})));
    for (int k = 0; k < 5; ++k)
        CHECK(near_r4(r4_1d(2 + k), static_cast<float>(r8_1d(1 + k))));
    CHECK_EQ(r4_1d(1), -1.0f);

    // 1D negative-stride strided r4 <- r8.
    r4_1d = 0.0f;
    CHECK(r4_1d.slice(range{7, 1, -2})._try_assign_direct(r8_1d.slice(range{2, 8, 2})));
    CHECK(near_r4(r4_1d(7), static_cast<float>(r8_1d(2))));
    CHECK(near_r4(r4_1d(5), static_cast<float>(r8_1d(4))));
    CHECK(near_r4(r4_1d(3), static_cast<float>(r8_1d(6))));
    CHECK(near_r4(r4_1d(1), static_cast<float>(r8_1d(8))));

    // 2D column fast path r4 <- r8 via operator= (generic SliceLike overload).
    fortran_array<f2c_r8, 2> r8_2d;
    fortran_array<f2c_r4, 2> r4_2d;
    r8_2d.resize(4, 4);
    r4_2d.resize(4, 4);
    r4_2d = -3.0f;
    for (int j = 1; j <= 4; ++j)
        for (int i = 1; i <= 4; ++i)
            r8_2d(i, j) = static_cast<double>(i) * 0.5 + static_cast<double>(j) * 10.0;

    CHECK(r4_2d.slice(range{1, 3, 1}, range{2, 4, 1})
              ._try_assign_direct(r8_2d.slice(range{2, 4, 1}, range{1, 3, 1})));
    for (int j = 0; j < 3; ++j)
        for (int i = 0; i < 3; ++i)
            CHECK(near_r4(r4_2d(1 + i, 2 + j), static_cast<float>(r8_2d(2 + i, 1 + j))));
    CHECK_EQ(r4_2d(4, 2), -3.0f);

    // 3D column fast path r4 <- r8 and i8 <- i4.
    fortran_array<f2c_r8, 3> r8_3d;
    fortran_array<f2c_r4, 3> r4_3d;
    r8_3d.resize(3, 3, 3);
    r4_3d.resize(3, 3, 3);
    r4_3d = 0.0f;
    for (int k = 1; k <= 3; ++k)
        for (int j = 1; j <= 3; ++j)
            for (int i = 1; i <= 3; ++i)
                r8_3d(i, j, k) = static_cast<double>(i + 10 * j + 100 * k) + 0.25;
    r4_3d.slice(range{1, 2, 1}, range{2, 3, 1}, range{1, 2, 1}) =
        r8_3d.slice(range{2, 3, 1}, range{1, 2, 1}, range{2, 3, 1});
    for (int k = 0; k < 2; ++k)
        for (int j = 0; j < 2; ++j)
            for (int i = 0; i < 2; ++i)
                CHECK(near_r4(r4_3d(1 + i, 2 + j, 1 + k),
                              static_cast<float>(r8_3d(2 + i, 1 + j, 2 + k))));

    fortran_array<f2c_i4, 2> i4_2d;
    fortran_array<f2c_i8, 2> i8_2d;
    i4_2d.resize(3, 3);
    i8_2d.resize(3, 3);
    i8_2d = 0;
    for (int j = 1; j <= 3; ++j)
        for (int i = 1; i <= 3; ++i)
            i4_2d(i, j) = i * 100 + j;
    CHECK(i8_2d.slice(range{1, 3, 1}, range{1, 2, 1})
              ._try_assign_direct(i4_2d.slice(range{1, 3, 1}, range{2, 3, 1})));
    CHECK_EQ(i8_2d(3, 2), static_cast<f2c_i8>(303));
}

// ── 4. fstring<0> char marker fallback & sub-component elem_span != sizeof(T) ──
void test_char_marker_and_component_span_fallback() {
    // Packed CHARACTER(4) 1D descriptor (works on both gfortran & ifort ABIs).
    char raw_src[24];
    char raw_dst[24];
    std::memcpy(raw_src, "AAAABBBBCCCCDDDDEEEEFFFF", 24);
    std::memcpy(raw_dst, "........................", 24);

    ptrdiff_t ext6[1] = {6};
    ptrdiff_t lb1[1] = {1};
    auto csrc = fortran_array<fstring<0>, 1>::from_contiguous(
        reinterpret_cast<fstring<0>*>(raw_src), ext6, lb1, size_t{4});
    auto cdst = fortran_array<fstring<0>, 1>::from_contiguous(
        reinterpret_cast<fstring<0>*>(raw_dst), ext6, lb1, size_t{4});

    // _try_assign_direct MUST return false for _is_char_marker!
    CHECK(!cdst.slice(range{2, 4, 1})._try_assign_direct(csrc.slice(range{1, 3, 1})));
    // Materialized to_arr() returns arr<fstring_dyn, 1>, preserving runtime char length.
    auto csrc_sub = csrc.slice(range{1, 3, 1}).to_arr();
    static_assert(std::is_same_v<decltype(csrc_sub), arr<fstring_dyn, 1>>);
    CHECK_EQ(std::string(csrc_sub(1).data(), csrc_sub(1).len()), std::string("AAAA"));
    CHECK_EQ(std::string(csrc_sub(3).data(), csrc_sub(3).len()), std::string("CCCC"));
    cdst.slice(range{2, 4, 1}) = csrc_sub;
    CHECK_EQ(std::string(raw_dst, 24), std::string("....AAAABBBBCCCC........"));

    // Overlapping shift on fstring<0> descriptor via materialized RHS preserves RHS-first.
    csrc.slice(range{2, 5, 1}) = csrc.slice(range{1, 4, 1}).to_arr();
    CHECK_EQ(std::string(raw_src, 24), std::string("AAAAAAAABBBBCCCCDDDDFFFF"));

    // 2D fstring<0> descriptor indexing & slice assignment.
    char raw_2d[36]; // 3x3 array of CHARACTER(4)
    for (int idx = 0; idx < 9; ++idx) {
        char ch = static_cast<char>('A' + idx);
        raw_2d[idx * 4 + 0] = ch;
        raw_2d[idx * 4 + 1] = ch;
        raw_2d[idx * 4 + 2] = '0';
        raw_2d[idx * 4 + 3] = static_cast<char>('1' + idx);
    }
    ptrdiff_t ext33[2] = {3, 3};
    ptrdiff_t lb11[2] = {1, 1};
    auto c2d = fortran_array<fstring<0>, 2>::from_contiguous(
        reinterpret_cast<fstring<0>*>(raw_2d), ext33, lb11, size_t{4});
    CHECK_EQ(std::string(c2d(2, 3).data(), c2d(2, 3).len()), std::string("HH08"));
    const auto& c2d_const = c2d;
    CHECK_EQ(std::string(c2d_const(3, 2).data(), c2d_const(3, 2).len()), std::string("FF06"));

    // Component sub-view where elem_span != sizeof(T): struct Pair { double x; double y; }.
    struct Pair { double x; double y; };
    std::vector<Pair> pairs(12);
    for (std::size_t i = 0; i < pairs.size(); ++i) {
        pairs[i].x = static_cast<double>(i + 1);
        pairs[i].y = -static_cast<double>(i + 1) * 100.0;
    }
    // Build a 2D (3x4) descriptor over pairs[..].x with stride_bytes = sizeof(Pair) = 16.
    fortran_array<double, 2> comp_x{};
#ifdef F2C_ABI_IFORT
    comp_x.base_addr = &pairs[0].x;
    comp_x.elem_len = sizeof(Pair);
    comp_x._rank = 2;
    comp_x._flags = 0x85;
    comp_x.dim[0] = {3, static_cast<ptrdiff_t>(sizeof(Pair)), 1};
    comp_x.dim[1] = {4, static_cast<ptrdiff_t>(3 * sizeof(Pair)), 1};
#else
    comp_x.data = &pairs[0].x;
    comp_x.span = static_cast<ptrdiff_t>(sizeof(Pair));
    comp_x.dtype.elem_len = sizeof(double);
    comp_x.dtype.rank = 2;
    comp_x.dim[0] = {1, 1, 3};
    comp_x.dim[1] = {3, 1, 4};
    comp_x.offset = -4;
#endif
    CHECK(!comp_x._contig_fast_ok());
    CHECK_EQ(comp_x(2, 3), 8.0);
    const auto& comp_x_const = comp_x;
    CHECK_EQ(comp_x_const(3, 4), 12.0);

    // Slice assign from component view into contiguous array MUST NOT take
    // _try_assign_direct (elem_span != sizeof(T)) and MUST NOT touch .y!
    fortran_array<double, 2> plain;
    plain.resize(3, 4);
    plain = 0.0;
    CHECK(!plain.slice(range{1, 3, 1}, range{1, 2, 1})
               ._try_assign_direct(comp_x.slice(range{1, 3, 1}, range{2, 3, 1})));
    plain.slice(range{1, 3, 1}, range{1, 2, 1}) =
        comp_x.slice(range{1, 3, 1}, range{2, 3, 1});
    for (int j = 1; j <= 2; ++j)
        for (int i = 1; i <= 3; ++i)
            CHECK_EQ(plain(i, j), comp_x(i, j + 1));

    // Write back into comp_x must preserve every pairs[i].y intact.
    comp_x.slice(range{1, 2, 1}, range{1, 2, 1}) = 777.0;
    CHECK_EQ(pairs[0].x, 777.0);
    CHECK_EQ(pairs[1].x, 777.0);
    CHECK_EQ(pairs[2].x, 3.0);
    for (std::size_t i = 0; i < pairs.size(); ++i)
        CHECK_EQ(pairs[i].y, -static_cast<double>(i + 1) * 100.0);
}

// ── 5. Multi-dim _contig_fast_ok() fast path vs strided & non-1 lbounds ──
void test_multidim_contig_fast_ok() {
    // 2D contiguous with non-default lower bounds lb = (-2, 5).
    std::vector<f2c_r8> buf2(4 * 5);
    for (std::size_t i = 0; i < buf2.size(); ++i) buf2[i] = static_cast<double>(i + 1);
    ptrdiff_t ext2[2] = {4, 5};
    ptrdiff_t lb2[2] = {-2, 5};
    auto fa2 = fortran_array<f2c_r8, 2>::from_contiguous(buf2.data(), ext2, lb2);
    CHECK(fa2._contig_fast_ok());
    const auto& fa2_c = fa2;
    for (int j = 5; j <= 9; ++j) {
        for (int i = -2; i <= 1; ++i) {
            const int flat = (i - (-2)) + (j - 5) * 4;
            CHECK_EQ(fa2(i, j), static_cast<double>(flat + 1));
            CHECK_EQ(fa2_c(i, j), static_cast<double>(flat + 1));
        }
    }
    fa2(-1, 7) = 999.5;
    CHECK_EQ(buf2[1 + 2 * 4], 999.5);

    // 3D contiguous with non-default lower bounds lb = (0, -1, 2).
    std::vector<f2c_r8> buf3(3 * 4 * 2);
    for (std::size_t i = 0; i < buf3.size(); ++i) buf3[i] = static_cast<double>(i * 2 + 1);
    ptrdiff_t ext3[3] = {3, 4, 2};
    ptrdiff_t lb3[3] = {0, -1, 2};
    auto fa3 = fortran_array<f2c_r8, 3>::from_contiguous(buf3.data(), ext3, lb3);
    CHECK(fa3._contig_fast_ok());
    const auto& fa3_c = fa3;
    for (int k = 2; k <= 3; ++k) {
        for (int j = -1; j <= 2; ++j) {
            for (int i = 0; i <= 2; ++i) {
                const int flat = i + (j + 1) * 3 + (k - 2) * 12;
                CHECK_EQ(fa3(i, j, k), static_cast<double>(flat * 2 + 1));
                CHECK_EQ(fa3_c(i, j, k), static_cast<double>(flat * 2 + 1));
            }
        }
    }

    // 2D non-contiguous dim-0 (strided slice descriptor: stride[0] = 2 -> !_contig_fast_ok()).
    auto strided_2d = fa2.slice(range{-2, 1, 2}, range{5, 9, 2}).to_descriptor();
    CHECK(!strided_2d._contig_fast_ok());
    const auto& strided_2d_c = strided_2d;
    CHECK_EQ(strided_2d(1, 1), fa2(-2, 5));
    CHECK_EQ(strided_2d(2, 1), fa2(0, 5));
    CHECK_EQ(strided_2d_c(2, 2), fa2(0, 7));
    CHECK_EQ(strided_2d_c(1, 3), fa2(-2, 9));
    strided_2d(2, 2) = -123.0;
    CHECK_EQ(fa2(0, 7), -123.0);

    // 3D negative dim-0 stride descriptor (!_contig_fast_ok()).
    auto rev_3d = fa3.slice(range{2, 0, -1}, range{-1, 2, 1}, range{3, 2, -1}).to_descriptor();
    CHECK(!rev_3d._contig_fast_ok());
    const auto& rev_3d_c = rev_3d;
    CHECK_EQ(rev_3d(1, 1, 1), fa3(2, -1, 3));
    CHECK_EQ(rev_3d_c(3, 4, 2), fa3(0, 2, 2));
}

// ── 6. Multi-dim _ew_leaf() lazy fusion (2D & 3D) ──
void test_multidim_ew_leaf_lazy_fusion() {
    fortran_array<f2c_r8, 2> a, b, c;
    a.resize(4, 4);
    b.resize(4, 4);
    c.resize(4, 4);
    for (int j = 1; j <= 4; ++j)
        for (int i = 1; i <= 4; ++i) {
            a(i, j) = static_cast<double>(i + 10 * j);
            b(i, j) = static_cast<double>(2 * i - j);
            c(i, j) = 0.0;
        }

    // 2D slice_view arithmetic builds lazy _ew_* expression (NOT eager arr).
    auto sa = a.slice(range{1, 3, 1}, range{2, 4, 1});
    auto sb = b.slice(range{1, 3, 1}, range{2, 4, 1});
    auto expr2 = sa * 2.0 + sb;
    static_assert(_is_ew_expr<decltype(expr2)>::value);
    static_assert(f2c_result_rank_v<decltype(expr2)> == 2);

    // Materialize via to_arr() & to_arr_ranked() on _ew_leaf(): preserves rank 2 & shape (3,3).
    auto leaf_arr = sa._ew_leaf().to_arr();
    auto leaf_ranked = sa._ew_leaf().to_arr_ranked();
    static_assert(std::is_same_v<decltype(leaf_arr), arr<f2c_r8, 2>>);
    static_assert(std::is_same_v<decltype(leaf_ranked), arr<f2c_r8, 2>>);
    CHECK_EQ(leaf_arr.extent(0), 3);
    CHECK_EQ(leaf_arr.extent(1), 3);
    CHECK_EQ(leaf_arr(2, 3), a(2, 4));
    CHECK_EQ(leaf_ranked(3, 1), a(3, 2));

    // Linear contiguous 2D slice (full dim-0) fuses directly via _assign_ew()!
    auto sc_lin = c.slice(range{1, 4, 1}, range{2, 4, 1});
    auto sa_lin = a.slice(range{1, 4, 1}, range{1, 3, 1});
    auto sb_lin = b.slice(range{1, 4, 1}, range{2, 4, 1});
    CHECK(sc_lin._assign_ew(sa_lin + sb_lin * 3.0));
    for (int j = 0; j < 3; ++j)
        for (int i = 1; i <= 4; ++i)
            CHECK(near_r8(c(i, 2 + j), a(i, 1 + j) + b(i, 2 + j) * 3.0));

    // Non-linear 2D sub-block lazy expression assignment.
    c = -1.0;
    c.slice(range{2, 4, 1}, range{1, 3, 1}) = expr2;
    for (int j = 0; j < 3; ++j)
        for (int i = 0; i < 3; ++i)
            CHECK(near_r8(c(2 + i, 1 + j), a(1 + i, 2 + j) * 2.0 + b(1 + i, 2 + j)));
    CHECK_EQ(c(1, 1), -1.0);

    // Overlapping 2D lazy expression: a(:, 2:4) = a(:, 1:3) + 100.0
    // _assign_ew MUST detect clash (return false); operator= must preserve RHS-first.
    fortran_array<f2c_r8, 2> ov;
    ov.resize(3, 4);
    for (int j = 1; j <= 4; ++j)
        for (int i = 1; i <= 3; ++i)
            ov(i, j) = static_cast<double>(i + 10 * j);
    CHECK(!ov.slice(range{1, 3, 1}, range{2, 4, 1})
               ._assign_ew(ov.slice(range{1, 3, 1}, range{1, 3, 1}) + 100.0));
    ov.slice(range{1, 3, 1}, range{2, 4, 1}) =
        ov.slice(range{1, 3, 1}, range{1, 3, 1}) + 100.0;
    for (int j = 2; j <= 4; ++j)
        for (int i = 1; i <= 3; ++i)
            CHECK(near_r8(ov(i, j), static_cast<double>(i + 10 * (j - 1)) + 100.0));

    // Element-for-element self-update: ov(:, 2:4) = ov(:, 2:4) * 2.0 + 1.0
    // Same base and stride -> safe in-place fusion!
    CHECK(ov.slice(range{1, 3, 1}, range{2, 4, 1})
              ._assign_ew(ov.slice(range{1, 3, 1}, range{2, 4, 1}) * 2.0 + 1.0));
    for (int j = 2; j <= 4; ++j)
        for (int i = 1; i <= 3; ++i)
            CHECK(near_r8(ov(i, j),
                          (static_cast<double>(i + 10 * (j - 1)) + 100.0) * 2.0 + 1.0));

    // 3D slice_view lazy fusion.
    fortran_array<f2c_r8, 3> u, v, w;
    u.resize(3, 3, 3);
    v.resize(3, 3, 3);
    w.resize(3, 3, 3);
    for (int k = 1; k <= 3; ++k)
        for (int j = 1; j <= 3; ++j)
            for (int i = 1; i <= 3; ++i) {
                u(i, j, k) = static_cast<double>(i + 10 * j + 100 * k);
                v(i, j, k) = static_cast<double>(k * 5);
                w(i, j, k) = 0.0;
            }
    auto expr3 = u.slice(range{1, 2, 1}, range{2, 3, 1}, range{1, 2, 1})
               - v.slice(range{1, 2, 1}, range{2, 3, 1}, range{1, 2, 1});
    static_assert(_is_ew_expr<decltype(expr3)>::value);
    static_assert(f2c_result_rank_v<decltype(expr3)> == 3);
    w.slice(range{2, 3, 1}, range{1, 2, 1}, range{2, 3, 1}) = expr3;
    for (int k = 0; k < 2; ++k)
        for (int j = 0; j < 2; ++j)
            for (int i = 0; i < 2; ++i)
                CHECK(near_r8(w(2 + i, 1 + j, 2 + k),
                              u(1 + i, 2 + j, 1 + k) - v(1 + i, 2 + j, 1 + k)));
}

// ── 7. _reshape_rv contiguous memcpy fast path, non-contiguous, ORDER, and PAD ──
void test_reshape_rv_paths() {
    // (a) Contiguous fast path: exact size 1D -> 2D.
    arr<f2c_r8, 1> src(12);
    for (int i = 1; i <= 12; ++i) src(i) = static_cast<double>(i * 10);
    auto r2 = reshape<2>(src, {3, 4});
    CHECK_EQ(r2.extent(0), 3);
    CHECK_EQ(r2.extent(1), 4);
    for (int j = 1; j <= 4; ++j)
        for (int i = 1; i <= 3; ++i)
            CHECK_EQ(r2(i, j), static_cast<double>((i + (j - 1) * 3) * 10));

    // (b) Contiguous fast path: truncation (total < m) and zero-size (total == 0).
    auto r_trunc = reshape<2>(src, {2, 3});
    CHECK_EQ(r_trunc.extent(0), 2);
    CHECK_EQ(r_trunc.extent(1), 3);
    CHECK_EQ(r_trunc(2, 3), 60.0);

    auto r_zero = reshape<2>(src, {0, 4});
    CHECK_EQ(r_zero.extent(0), 0);
    CHECK_EQ(r_zero.extent(1), 4);
    CHECK_EQ(r_zero.capacity(), 0);

    // (c) Non-contiguous source (row_proxy / strided slice_view) -> must NOT memcpy!
    fortran_array<f2c_r8, 2> fa;
    fa.resize(4, 3);
    for (int j = 1; j <= 3; ++j)
        for (int i = 1; i <= 4; ++i)
            fa(i, j) = static_cast<double>(i + 10 * j);
    auto strided = fa.slice(range{1, 4, 2}, range{1, 3, 1}); // 2x3 = 6 elems: 11,13,21,23,31,33
    auto r_nc = reshape<2>(strided, {3, 2});
    CHECK_EQ(r_nc(1, 1), 11.0);
    CHECK_EQ(r_nc(2, 1), 13.0);
    CHECK_EQ(r_nc(3, 1), 21.0);
    CHECK_EQ(r_nc(1, 2), 23.0);
    CHECK_EQ(r_nc(2, 2), 31.0);
    CHECK_EQ(r_nc(3, 2), 33.0);

    // (d) PAD path without ORDER (total > m, cyclic pad).
    arr<f2c_i4, 1> s4(4);
    for (int i = 1; i <= 4; ++i) s4(i) = i;
    arr<f2c_i4, 1> pad(2);
    pad(1) = -10;
    pad(2) = -20;
    auto r_pad = reshape<2>(s4, {3, 3}, pad);
    CHECK_EQ(r_pad(1, 1), 1);
    CHECK_EQ(r_pad(1, 2), 4);
    CHECK_EQ(r_pad(2, 2), -10);
    CHECK_EQ(r_pad(3, 2), -20);
    CHECK_EQ(r_pad(1, 3), -10);
    CHECK_EQ(r_pad(2, 3), -20);
    CHECK_EQ(r_pad(3, 3), -10);

    // (e) ORDER permutation (transpose) with and without PAD.
    arr<f2c_i4, 1> s6(6);
    for (int i = 1; i <= 6; ++i) s6(i) = i * 10;
    arr<f2c_i4, 1> ord2(2);
    ord2(1) = 2;
    ord2(2) = 1;
    auto r_ord = reshape<2>(s6, {2, 3}, arr<f2c_i4, 1>(), ord2);
    CHECK_EQ(r_ord(1, 1), 10);
    CHECK_EQ(r_ord(1, 2), 20);
    CHECK_EQ(r_ord(1, 3), 30);
    CHECK_EQ(r_ord(2, 1), 40);
    CHECK_EQ(r_ord(2, 2), 50);
    CHECK_EQ(r_ord(2, 3), 60);

    auto r_ord_pad = reshape<2>(s4, {2, 4}, pad, ord2);
    CHECK_EQ(r_ord_pad(1, 1), 1);
    CHECK_EQ(r_ord_pad(1, 4), 4);
    CHECK_EQ(r_ord_pad(2, 1), -10);
    CHECK_EQ(r_ord_pad(2, 2), -20);
    CHECK_EQ(r_ord_pad(2, 3), -10);
    CHECK_EQ(r_ord_pad(2, 4), -20);
}

// ── 8. fstring<N> trivial default ctor vs value-init {} ──
static fstring<32> g_static_fstring;

void test_fstring_trivial_default_vs_value_init() {
    static_assert(std::is_trivially_default_constructible_v<fstring<16>>);
    static_assert(std::is_trivially_default_constructible_v<fstring<8196>>);
    static_assert(std::is_trivially_copyable_v<fstring<16>>);
    static_assert(std::is_trivially_destructible_v<fstring<16>>);

    // Static/global object is zero-initialized in .bss.
    for (std::size_t i = 0; i < 32; ++i) CHECK_EQ(g_static_fstring.data()[i], '\0');

    // Default-init into a sentinel-filled buffer does NOT zero-fill (proves
    // trivial default constructor skips memset).
    alignas(fstring<16>) unsigned char raw_def[sizeof(fstring<16>)];
    std::memset(raw_def, 0xA5, sizeof(raw_def));
    fstring<16>* p_def = new (raw_def) fstring<16>;
    bool all_sentinel = true;
    for (std::size_t i = 0; i < 16; ++i) {
        if (static_cast<unsigned char>(p_def->data()[i]) != 0xA5) all_sentinel = false;
    }
    CHECK(all_sentinel);

    // Value-init `{}` into a sentinel-filled buffer MUST zero-fill every byte.
    alignas(fstring<16>) unsigned char raw_val[sizeof(fstring<16>)];
    std::memset(raw_val, 0xA5, sizeof(raw_val));
    fstring<16>* p_val = new (raw_val) fstring<16>{};
    bool all_zero = true;
    for (std::size_t i = 0; i < 16; ++i) {
        if (p_val->data()[i] != '\0') all_zero = false;
    }
    CHECK(all_zero);

    // Assignment space-pads regardless of prior uninitialized bytes.
    *p_def = "HI";
    CHECK_EQ(p_def->data()[0], 'H');
    CHECK_EQ(p_def->data()[1], 'I');
    for (std::size_t i = 2; i < 16; ++i) CHECK_EQ(p_def->data()[i], ' ');

    // Container arr<fstring<8>, 1> default-constructs zero-initialized elements.
    arr<fstring<8>, 1> sa(3);
    for (int k = 1; k <= 3; ++k)
        for (std::size_t i = 0; i < 8; ++i)
            CHECK_EQ(sa(k).data()[i], '\0');
}

}  // namespace

int main() {
    test_1d_slice_view_direct_and_overlap();
    test_2d_3d_slice_view_direct_and_overlap();
    test_cross_type_direct_assign();
    test_char_marker_and_component_span_fallback();
    test_multidim_contig_fast_ok();
    test_multidim_ew_leaf_lazy_fusion();
    test_reshape_rv_paths();
    test_fstring_trivial_default_vs_value_init();
    return rt_check::done();
}
