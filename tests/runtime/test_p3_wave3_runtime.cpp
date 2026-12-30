// Runtime contract tests for Wave 3 performance optimizations:
//   1. Generalized N-D (3D/5D) single-all_bound fortran_array::operator() -> section_view_1d
//   2. Interleaved same-stride disjointness in _ew_flat::_clash & slice_view::_ew_leaf_t::_clash
//   3. Disjoint strided 2D/3D slice_view::_try_assign_direct + overlap safety
//   4. farrs::to_arr() && rvalue owning copy (no dangling view)
//   5. section_arg SBO + contiguous alias + strided 1D copy-in/copy-back
//   6. Small 6x6 / 3x3 matmul + contiguous fortran_array matmul

#include "runtime/common.h"
#undef NDEBUG
#include <cassert>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <type_traits>
#include <vector>

static bool near(double a, double b, double tol = 1e-12) {
    return std::fabs(a - b) <= tol;
}

static void test_nd_single_all_bound_section_view_1d() {
    // 5D descriptor mimicking ElastoDyn rthsdat.plinveles(2, 2, 3, 2, 3)
    std::vector<double> buf(2 * 2 * 3 * 2 * 3, 0.0);
    auto a = f2c::fortran_array<double, 5>::from_contiguous(
        buf.data(), {2, 2, 3, 2, 3}, {1, 1, 1, 0, 1});
    for (int i5 = 1; i5 <= 3; ++i5)
        for (int i4 = 0; i4 <= 1; ++i4)
            for (int i3 = 1; i3 <= 3; ++i3)
                for (int i2 = 1; i2 <= 2; ++i2)
                    for (int i1 = 1; i1 <= 2; ++i1)
                        a(i1, i2, i3, i4, i5) =
                            10000.0 * i1 + 1000.0 * i2 + 100.0 * i3 + 10.0 * i4 + i5;

    auto s5 = a(2, 1, 3, 0, f2c::sec::all);
    // Wave 3 contract: N-D single-all_bound slice returns lightweight section_view_1d.
    assert((std::is_same_v<decltype(s5), f2c::section_view_1d<double, 5, false>>));
    assert(s5.size() == 3);
    assert(near(s5.flat_elem(0), 21301.0));
    assert(near(s5.flat_elem(1), 21302.0));
    assert(near(s5.flat_elem(2), 21303.0));

    // 3D leading all_bound (contiguous column)
    std::vector<double> b3(3 * 2 * 2, 0.0);
    auto rqs = f2c::fortran_array<double, 3>::from_contiguous(
        b3.data(), {3, 2, 2}, {1, 1, 1});
    for (int k = 1; k <= 2; ++k)
        for (int j = 1; j <= 2; ++j)
            for (int i = 1; i <= 3; ++i)
                rqs(i, j, k) = i + 10.0 * j + 100.0 * k;
    auto c3 = rqs(f2c::sec::all, 2, 1);
    assert((std::is_same_v<decltype(c3), f2c::section_view_1d<double, 3, false>>));
    assert(c3.contiguous());
    assert(c3.size() == 3);
    assert(near(c3.flat_elem(0), 121.0));
    assert(near(c3.flat_elem(2), 123.0));

    // Interleaved same-stride arithmetic: row 1 += row 2 + vec
    f2c::array<double, 1, f2c::ext<3, 1>, f2c::own> addv{{1.0, 2.0, 3.0}};
    a(1, 1, 2, 0, f2c::sec::all) = addv + a(2, 1, 2, 0, f2c::sec::all);
    assert(near(a(1, 1, 2, 0, 1), 21202.0));
    assert(near(a(1, 1, 2, 0, 2), 21204.0));
    assert(near(a(1, 1, 2, 0, 3), 21206.0));
    // Verify interleaved clash check reports disjoint for distinct rows with same stride > 1.
    auto lhs_s = a(1, 1, 2, 0, f2c::sec::all);
    auto rhs_s = a(2, 1, 2, 0, f2c::sec::all);
    auto leaf = rhs_s._ew_leaf();
    const std::uintptr_t base = reinterpret_cast<std::uintptr_t>(&lhs_s.flat_elem(0));
    const std::uintptr_t last = reinterpret_cast<std::uintptr_t>(&lhs_s.flat_elem(2));
    assert(!leaf._clash(base, last, base, static_cast<std::ptrdiff_t>(24)));

    // Overlapping same-row shifted slice MUST still stage safely (no corruption).
    std::vector<double> ov(10);
    for (int i = 0; i < 10; ++i) ov[static_cast<std::size_t>(i)] = static_cast<double>(i + 1);
    auto dov = f2c::fortran_array<double, 2>::from_contiguous(ov.data(), {2, 5}, {1, 1});
    // Row 1 elements at indices 0, 2, 4, 6, 8: [1, 3, 5, 7, 9]
    // Shift right by 1 element along dim 1: dov(1, 2:5) = dov(1, 1:4)
    dov(1, {2, 5}) = dov(1, {1, 4});
    assert(near(dov(1, 1), 1.0));
    assert(near(dov(1, 2), 1.0));
    assert(near(dov(1, 3), 3.0));
    assert(near(dov(1, 4), 5.0));
    assert(near(dov(1, 5), 7.0));
}

static void test_strided_nd_slice_assign() {
    // ElastoDyn pattern: plinveles(k, j, :, :, :) = plinveleq(:, :, :)
    std::vector<double> dst_buf(2 * 2 * 3 * 2 * 3, -1.0);
    std::vector<double> src_buf(3 * 2 * 3, 0.0);
    auto dst = f2c::fortran_array<double, 5>::from_contiguous(
        dst_buf.data(), {2, 2, 3, 2, 3}, {1, 1, 1, 0, 1});
    auto src = f2c::fortran_array<double, 3>::from_contiguous(
        src_buf.data(), {3, 2, 3}, {1, 0, 1});
    for (int k = 1; k <= 3; ++k)
        for (int j = 0; j <= 1; ++j)
            for (int i = 1; i <= 3; ++i)
                src(i, j, k) = i * 100.0 + j * 10.0 + k;

    dst(2, 1, f2c::sec::all, f2c::sec::all, f2c::sec::all) =
        src(f2c::sec::all, f2c::sec::all, f2c::sec::all);
    for (int k = 1; k <= 3; ++k)
        for (int j = 0; j <= 1; ++j)
            for (int i = 1; i <= 3; ++i) {
                assert(near(dst(2, 1, i, j, k), src(i, j, k)));
                assert(near(dst(1, 1, i, j, k), -1.0));
            }

    // 2D strided slice assignment
    std::vector<double> d2b(2 * 3 * 4, 0.0), s2b(3 * 4, 0.0);
    auto d2 = f2c::fortran_array<double, 3>::from_contiguous(d2b.data(), {2, 3, 4}, {1, 1, 1});
    auto s2 = f2c::fortran_array<double, 2>::from_contiguous(s2b.data(), {3, 4}, {1, 1});
    for (int j = 1; j <= 4; ++j)
        for (int i = 1; i <= 3; ++i)
            s2(i, j) = i * 10.0 + j;
    d2(2, f2c::sec::all, f2c::sec::all) = s2(f2c::sec::all, f2c::sec::all);
    for (int j = 1; j <= 4; ++j)
        for (int i = 1; i <= 3; ++i) {
            assert(near(d2(2, i, j), s2(i, j)));
            assert(near(d2(1, i, j), 0.0));
        }
}

static f2c::array<double, 1, f2c::ext<3, 1>, f2c::own> make_farrs3(double a, double b, double c) {
    f2c::array<double, 1, f2c::ext<3, 1>, f2c::own> r{{a, b, c}};
    return r;
}

static void test_farrs_rvalue_to_arr_owns() {
    // Calling .to_arr() on an rvalue farrs MUST return an owning arr (not a dangling view).
    auto owned = make_farrs3(11.0, 22.0, 33.0).to_arr();
    assert(!owned._is_view());
    assert(owned.extent(0) == 3);
    assert(near(owned(1), 11.0));
    assert(near(owned(2), 22.0));
    assert(near(owned(3), 33.0));
}

static void test_section_arg_sbo_and_alias() {
    // Contiguous 3x3 slice_view<2> aliases parent directly without copying.
    std::vector<double> m3(3 * 3 * 2, 0.0);
    auto a3 = f2c::fortran_array<double, 3>::from_contiguous(m3.data(), {3, 3, 2}, {1, 1, 1});
    a3(1, 1, 2) = 42.0;
    {
        auto ad = f2c::arg_section(a3(f2c::sec::all, f2c::sec::all, 2), true);
        assert(ad.data() == &a3(1, 1, 2));
        ad.data()[4] = 99.0;
        ad.copy_back();
    }
    assert(near(a3(2, 2, 2), 99.0));

    // Non-contiguous 1D strided slice: copy-in + copy-back.
    std::vector<double> m2(4 * 3, 0.0);
    auto a2 = f2c::fortran_array<double, 2>::from_contiguous(m2.data(), {4, 3}, {1, 1});
    a2(2, 1) = 1.0; a2(2, 2) = 2.0; a2(2, 3) = 3.0;
    {
        auto ad = f2c::arg_section(a2(2, f2c::sec::all), true);
        assert(near(ad.data()[0], 1.0));
        assert(near(ad.data()[1], 2.0));
        assert(near(ad.data()[2], 3.0));
        ad.data()[0] = 10.0; ad.data()[1] = 20.0; ad.data()[2] = 30.0;
        ad.copy_back();
    }
    assert(near(a2(2, 1), 10.0) && near(a2(2, 2), 20.0) && near(a2(2, 3), 30.0));

    // copy_back=false must leave parent untouched.
    {
        auto ad = f2c::arg_section(a2(2, f2c::sec::all), false);
        ad.data()[0] = -999.0;
    }
    assert(near(a2(2, 1), 10.0));
}

static void test_small_matmul_and_desc_matmul() {
    // 6x6 * 6x6 and 6x6 * 6 (BeamDyn hot sizes)
    std::vector<double> ab(36), bb(36), vb(6);
    auto A = f2c::fortran_array<double, 2>::from_contiguous(ab.data(), {6, 6}, {1, 1});
    auto B = f2c::fortran_array<double, 2>::from_contiguous(bb.data(), {6, 6}, {1, 1});
    auto v = f2c::fortran_array<double, 1>::from_contiguous(vb.data(), {6}, {1});
    for (int j = 1; j <= 6; ++j) {
        v(j) = static_cast<double>(j);
        for (int i = 1; i <= 6; ++i) {
            A(i, j) = static_cast<double>(i + 2 * j);
            B(i, j) = static_cast<double>(3 * i - j);
        }
    }
    auto C = f2c::matmul(A, B);
    for (int j = 1; j <= 6; ++j) {
        for (int i = 1; i <= 6; ++i) {
            double ref = 0.0;
            for (int k = 1; k <= 6; ++k) ref += A(i, k) * B(k, j);
            assert(near(C(i, j), ref));
        }
    }
    auto y = f2c::matmul(A, v);
    for (int i = 1; i <= 6; ++i) {
        double ref = 0.0;
        for (int k = 1; k <= 6; ++k) ref += A(i, k) * v(k);
        assert(near(y(i), ref));
    }
    auto z = f2c::matmul(v, A);
    for (int j = 1; j <= 6; ++j) {
        double ref = 0.0;
        for (int k = 1; k <= 6; ++k) ref += v(k) * A(k, j);
        assert(near(z(j), ref));
    }
}

int main() {
    test_nd_single_all_bound_section_view_1d();
    test_strided_nd_slice_assign();
    test_farrs_rvalue_to_arr_owns();
    test_section_arg_sbo_and_alias();
    test_small_matmul_and_desc_matmul();
    std::printf("PASS: test_p3_wave3_runtime\n");
    return 0;
}
