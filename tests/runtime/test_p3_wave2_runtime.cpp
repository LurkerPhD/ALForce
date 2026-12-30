// Runtime contract tests for Wave 2 performance optimizations:
//   1. fortran_array::_elem_span() complex (f2c_c8 / f2c_c16) contract guard
//   2. for_each_1d extents 0..17 and negative/empty guard
//   3. 2D slice_view::_assign_ew (self-accum, inline rvalue reshape<2> via
//      _ew_own, 3D plane, spread, overlap clash, negative stride) + _ew_fa 2D
//   4. Zero-copy rvalue reshape<2>(arr<T, 1>&&, arr<S, 1>)
//   5. pow_int (real/int/complex fast exponents) & sum(pow(farrs<double,3,1>, 2))

#include "runtime/common.h"
#undef NDEBUG
#include <cassert>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <vector>

static bool near(double a, double b, double tol = 1e-12) {
    return std::fabs(a - b) <= tol;
}

static bool near_c16(f2c_c16 a, f2c_c16 b, double tol = 1e-12) {
    return near(a.r, b.r, tol) && near(a.i, b.i, tol);
}

static void test_complex_elem_span() {
    // 4D complex descriptor (Wannier90 oo_r / oo_dadb pattern).
    std::vector<f2c_c16> buf(2 * 3 * 2 * 3);
    for (std::size_t i = 0; i < buf.size(); ++i) {
        buf[i] = f2c_c16{static_cast<double>(i + 1), -static_cast<double>(i + 1) * 0.5};
    }
    auto d = f2c::fortran_array<f2c_c16, 4>::from_contiguous(
        buf.data(), {2, 3, 2, 3}, {1, 1, 1, 1});
    assert(d._elem_span() == static_cast<ptrdiff_t>(sizeof(f2c_c16)));
    assert(near_c16(d(2, 3, 2, 3), buf.back()));
    assert(near_c16(d(1, 2, 1, 2), buf[0 + 1 * 2 + 0 * 6 + 1 * 12]));

    // gfortran span == 0 fallback to dtype.elem_len.
#ifndef F2C_ABI_IFORT
    auto d0 = d;
    d0.span = 0;
    assert(d0._elem_span() == static_cast<ptrdiff_t>(sizeof(f2c_c16)));
    assert(near_c16(d0(2, 3, 2, 3), buf.back()));

    // Non-default span (component section of struct containing two f2c_c16).
    struct PairC { f2c_c16 a; f2c_c16 b; };
    PairC pairs[4] = {
        {{1, 2}, {10, 20}}, {{3, 4}, {30, 40}},
        {{5, 6}, {50, 60}}, {{7, 8}, {70, 80}},
    };
    auto dc = f2c::fortran_array<f2c_c16, 2>::from_contiguous(
        &pairs[0].a, {2, 2}, {1, 1});
    dc.span = static_cast<ptrdiff_t>(sizeof(PairC));
    assert(dc._elem_span() == static_cast<ptrdiff_t>(sizeof(PairC)));
    assert(near_c16(dc(1, 1), {1, 2}));
    assert(near_c16(dc(2, 1), {3, 4}));
    assert(near_c16(dc(1, 2), {5, 6}));
    assert(near_c16(dc(2, 2), {7, 8}));
#endif

    // f2c_c8 check.
    f2c_c8 c8buf[4] = {{1.f, -1.f}, {2.f, -2.f}, {3.f, -3.f}, {4.f, -4.f}};
    auto d8 = f2c::fortran_array<f2c_c8, 2>::from_contiguous(
        c8buf, {2, 2}, {1, 1});
    assert(d8._elem_span() == static_cast<ptrdiff_t>(sizeof(f2c_c8)));
    assert(near(d8(2, 2).r, 4.0) && near(d8(2, 2).i, -4.0));
}

static void test_for_each_1d() {
    for (ptrdiff_t n : std::initializer_list<ptrdiff_t>{-3, 0, 1, 2, 3, 4, 5, 17}) {
        ptrdiff_t sum = 0;
        ptrdiff_t count = 0;
        f2c::for_each_1d(n, [&](ptrdiff_t i) {
            sum += i + 1;
            ++count;
        });
        const ptrdiff_t exp_n = n > 0 ? n : 0;
        assert(count == exp_n);
        assert(sum == exp_n * (exp_n + 1) / 2);
    }
}

static void test_2d_slice_view_assign_ew_and_clash() {
    // 1. Non-contiguous 2D submatrix self-accumulation (dftbplus sparse2dense pattern).
    const int N = 8;
    std::vector<f2c_c16> sq_buf(N * N, f2c_c16{0.0, 0.0});
    auto square = f2c::fortran_array<f2c_c16, 2>::from_contiguous(
        sq_buf.data(), {N, N}, {1, 1});
    for (int j = 1; j <= N; ++j)
        for (int i = 1; i <= N; ++i)
            square(i, j) = f2c_c16{static_cast<double>(i * 10 + j), 1.0};

    std::vector<double> orig_buf(32);
    for (int k = 0; k < 32; ++k) orig_buf[k] = static_cast<double>(k + 1);
    auto orig = f2c::fortran_array<double, 1>::from_contiguous(
        orig_buf.data(), {32}, {1});

    const int jj = 2, ii = 3, norb2 = 3, norb1 = 4, iorig = 5;
    const f2c_c16 phase{0.5, -0.25};

    // Build expected snapshot before update.
    std::vector<f2c_c16> expected = sq_buf;
    for (int c = 0; c < norb1; ++c) {
        for (int r = 0; r < norb2; ++r) {
            const double ov = orig_buf[(iorig - 1) + c * norb2 + r];
            const int idx = (ii + c - 1) * N + (jj + r - 1);
            expected[idx] = expected[idx] + phase * ov;
        }
    }

    auto lhs = square({jj, jj + norb2 - 1}, {ii, ii + norb1 - 1});
    // Inline rvalue reshape<2> MUST stay a lazy _ew_expr (wrapping _ew_own)
    // and take the zero-allocation 2D _assign_ew fast path directly!
    auto rval_expr = square({jj, jj + norb2 - 1}, {ii, ii + norb1 - 1})
        + phase * f2c::reshape<2>(
              orig({iorig, iorig + norb1 * norb2 - 1}).to_arr(),
              f2c::array<f2c_i4, 1>({norb2, norb1}));
    constexpr bool rval_is_ew = f2c::_is_ew_expr<decltype(rval_expr)>::value;
    assert(rval_is_ew);
    if constexpr (rval_is_ew) {
        assert(lhs._assign_ew(rval_expr));
    }
    for (std::size_t k = 0; k < sq_buf.size(); ++k) {
        assert(near_c16(sq_buf[k], expected[k]));
    }
    // Second pass using lvalue reshaped arr as well.
    for (int c = 0; c < norb1; ++c) {
        for (int r = 0; r < norb2; ++r) {
            const double ov = orig_buf[(iorig - 1) + c * norb2 + r];
            const int idx = (ii + c - 1) * N + (jj + r - 1);
            expected[idx] = expected[idx] + phase * ov;
        }
    }
    auto reshaped = f2c::reshape<2>(
        orig({iorig, iorig + norb1 * norb2 - 1}).to_arr(),
        f2c::array<f2c_i4, 1>({norb2, norb1}));
    auto expr = square({jj, jj + norb2 - 1}, {ii, ii + norb1 - 1}) + phase * reshaped;
    assert(lhs._assign_ew(expr));
    for (std::size_t k = 0; k < sq_buf.size(); ++k) {
        assert(near_c16(sq_buf[k], expected[k]));
    }

    // 2. 2D slice of a 3D descriptor (tblite multipole amat_dd(:, :, ipair) pattern).
    std::vector<double> a3_buf(3 * 3 * 4, 1.0);
    auto amat_dd = f2c::fortran_array<double, 3>::from_contiguous(
        a3_buf.data(), {3, 3, 4}, {1, 1, 1});
    f2c::array<double, 2, f2c::ext<3, 3, 1, 1>, f2c::own> r_dd, d_dd;
    for (int j = 1; j <= 3; ++j)
        for (int i = 1; i <= 3; ++i) {
            r_dd(i, j) = static_cast<double>(i + 2 * j);
            d_dd(i, j) = static_cast<double>(3 * i - j);
        }
    auto plane = amat_dd(f2c::sec::all, f2c::sec::all, 2);
    auto plane_expr = amat_dd(f2c::sec::all, f2c::sec::all, 2) + 0.5 * (r_dd + d_dd);
    assert(plane._assign_ew(plane_expr));
    for (int j = 1; j <= 3; ++j)
        for (int i = 1; i <= 3; ++i)
            assert(near(amat_dd(i, j, 2), 1.0 + 0.5 * (r_dd(i, j) + d_dd(i, j))));

    // 3. 2D slice with lazy spread (s-dftd3 gcp sigma(:,:) = sigma(:,:) + spread * spread).
    std::vector<double> sig_buf(9, 2.0);
    auto sigma = f2c::fortran_array<double, 2>::from_contiguous(sig_buf.data(), {3, 3}, {1, 1});
    f2c::array<double, 1, f2c::ext<3, 1>, f2c::own> dg, vec;
    dg(1) = 1.0; dg(2) = 2.0; dg(3) = 3.0;
    vec(1) = 4.0; vec(2) = 5.0; vec(3) = 6.0;
    auto sig_lhs = sigma(f2c::sec::all, f2c::sec::all);
    auto sig_expr = sigma(f2c::sec::all, f2c::sec::all)
        + f2c::spread(dg, 1, 3) * f2c::spread(vec, 2, 3) * 0.5;
    assert(sig_lhs._assign_ew(sig_expr));
    for (int j = 1; j <= 3; ++j)
        for (int i = 1; i <= 3; ++i)
            assert(near(sigma(i, j), 2.0 + 0.5 * dg(j) * vec(i)));

    // 4. Shifted overlap MUST clash and decline _assign_ew, then operator= computes exact result.
    std::vector<double> m_buf(36);
    for (int k = 0; k < 36; ++k) m_buf[k] = static_cast<double>(k + 1);
    auto mat = f2c::fortran_array<double, 2>::from_contiguous(m_buf.data(), {6, 6}, {1, 1});
    std::vector<double> snap = m_buf;
    auto ov_lhs = mat({1, 4}, {1, 4});
    auto ov_expr = mat({2, 5}, {1, 4}) + 10.0;
    assert(!ov_lhs._assign_ew(ov_expr));
    mat({1, 4}, {1, 4}) = mat({2, 5}, {1, 4}) + 10.0;
    for (int c = 1; c <= 4; ++c)
        for (int r = 1; r <= 4; ++r)
            assert(near(mat(r, c), snap[(c - 1) * 6 + r] + 10.0));

    // 5. Reversed-stride overlap MUST clash and decline _assign_ew, then operator= computes exact result.
    for (int k = 0; k < 36; ++k) m_buf[k] = static_cast<double>(k + 1);
    snap = m_buf;
    auto rev_lhs = mat({1, 4}, {1, 4});
    auto rev_expr = mat({4, 1, -1}, {1, 4}) + 1.0;
    assert(!rev_lhs._assign_ew(rev_expr));
    mat({1, 4}, {1, 4}) = mat({4, 1, -1}, {1, 4}) + 1.0;
    for (int c = 1; c <= 4; ++c)
        for (int r = 1; r <= 4; ++r)
            assert(near(mat(r, c), snap[(c - 1) * 6 + (4 - r)] + 1.0));

    // 6. Strided self-accumulation (step = 2 and negative step = -1) MUST succeed in-place.
    for (int k = 0; k < 36; ++k) m_buf[k] = static_cast<double>(k + 1);
    snap = m_buf;
    auto st_lhs = mat({1, 5, 2}, {2, 6, 2});
    auto st_expr = mat({1, 5, 2}, {2, 6, 2}) * 2.0 + 3.0;
    assert(st_lhs._assign_ew(st_expr));
    for (int c : {2, 4, 6})
        for (int r : {1, 3, 5})
            assert(near(mat(r, c), snap[(c - 1) * 6 + (r - 1)] * 2.0 + 3.0));

    // 7. Whole-descriptor _ew_fa inside 2D slice_view::_assign_ew.
    std::vector<double> b_buf(16);
    for (int k = 0; k < 16; ++k) b_buf[k] = static_cast<double>(k + 1);
    auto bdesc = f2c::fortran_array<double, 2>::from_contiguous(b_buf.data(), {4, 4}, {1, 1});
    for (int k = 0; k < 36; ++k) m_buf[k] = 100.0;
    auto fa_lhs = mat({2, 5}, {2, 5});
    auto fa_expr = mat({2, 5}, {2, 5}) + bdesc;
    assert(fa_lhs._assign_ew(fa_expr));
    for (int c = 1; c <= 4; ++c)
        for (int r = 1; r <= 4; ++r)
            assert(near(mat(r + 1, c + 1), 100.0 + bdesc(r, c)));
}

static void test_rvalue_reshape_zero_copy() {
    // Heap-backed (>16 elements exceeds _small_buffer<double, 16>): must steal exact pointer!
    f2c::arr<double, 1> src(24);
    for (int i = 1; i <= 24; ++i) src(i) = static_cast<double>(i * 3);
    const double* orig_ptr = src.data();
    auto r = f2c::reshape<2>(std::move(src), f2c::array<f2c_i4, 1>({4, 6}));
    assert(r.data() == orig_ptr);
    assert(r.extent(0) == 4 && r.extent(1) == 6);
    for (int c = 1; c <= 6; ++c)
        for (int rw = 1; rw <= 4; ++rw)
            assert(near(r(rw, c), static_cast<double>(((c - 1) * 4 + rw) * 3)));

    // Small-buffer (<=16 elements): values preserved with zero heap allocation.
    f2c::arr<double, 1> sbo_src(12);
    for (int i = 1; i <= 12; ++i) sbo_src(i) = static_cast<double>(i * 2);
    auto r_sbo = f2c::reshape<2>(std::move(sbo_src), f2c::array<f2c_i4, 1>({3, 4}));
    assert(r_sbo.extent(0) == 3 && r_sbo.extent(1) == 4);
    for (int c = 1; c <= 4; ++c)
        for (int rw = 1; rw <= 3; ++rw)
            assert(near(r_sbo(rw, c), static_cast<double>(((c - 1) * 3 + rw) * 2)));

    // Mismatched size must still fall back safely (truncate/pad).
    f2c::arr<double, 1> small_src(4);
    for (int i = 1; i <= 4; ++i) small_src(i) = static_cast<double>(i);
    auto r2 = f2c::reshape<2>(std::move(small_src), f2c::array<f2c_i4, 1>({2, 3}));
    assert(r2.extent(0) == 2 && r2.extent(1) == 3);
    assert(near(r2(1, 1), 1.0) && near(r2(2, 2), 4.0) && near(r2(1, 3), 0.0));
}

static void test_pow_int_and_sum_farrs() {
    f2c::array<double, 1, f2c::ext<3, 1>, f2c::own> rij;
    rij(1) = 3.0; rij(2) = -4.0; rij(3) = 12.0;
    assert(near(f2c::sum(f2c::pow(rij, 2)), 169.0));
    assert(near(f2c::sum(f2c::pow(rij, 3)), 27.0 - 64.0 + 1728.0));

    // Complex pow_int fast exponents.
    const f2c_c16 z{2.0, -3.0};
    assert(near_c16(f2c::pow_int(z, 0), {1.0, 0.0}));
    assert(near_c16(f2c::pow_int(z, 1), z));
    assert(near_c16(f2c::pow_int(z, 2), z * z));
    assert(near_c16(f2c::pow_int(z, 3), z * z * z));
    assert(near_c16(f2c::pow_int(z, -1), f2c_c16{1.0, 0.0} / z));
    assert(near_c16(f2c::pow_int(z, -2), f2c_c16{1.0, 0.0} / (z * z)));
    assert(near_c16(f2c::pow_int(z, 5), z * z * z * z * z));

    const f2c_c8 z8{1.5f, 2.0f};
    const f2c_c8 z8_2 = z8 * z8;
    const f2c_c8 z8_inv = f2c_c8{1.0f, 0.0f} / z8;
    assert(near(f2c::pow_int(z8, 2).r, z8_2.r, 1e-5) && near(f2c::pow_int(z8, 2).i, z8_2.i, 1e-5));
    assert(near(f2c::pow_int(z8, -1).r, z8_inv.r, 1e-5) && near(f2c::pow_int(z8, -1).i, z8_inv.i, 1e-5));
}

int main() {
    test_complex_elem_span();
    test_for_each_1d();
    test_2d_slice_view_assign_ew_and_clash();
    test_rvalue_reshape_zero_copy();
    test_pow_int_and_sum_farrs();
    std::printf("test_p3_wave2_runtime: PASS\n");
    return 0;
}
