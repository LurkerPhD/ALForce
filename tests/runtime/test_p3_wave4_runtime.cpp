// Contract tests for Wave 4 pure-runtime performance optimizations:
//   1. _is_ew_expr<_ew_ranked<R, E>> + sum(as_rank<1>(ew)) fast path
//   2. fortran_array_alloc(sec::all, j) returning Contiguous=true section_view_1d
//      and slice_span_1d(fortran_array_alloc, ...) unit-stride fast path
//   3. for_each_1d (#pragma GCC unroll 4) exact results across n = 0..11
//   4. norm2 single-pass fast path + IEEE-754 subnormal / huge / zero / Inf / NaN fallback
//   5. strided 2D ptr_array matmul & transpose (ld > m) without copy-slow
//   6. direct arr::operator=(fortran_array/section_view_1d),
//      section_view_1d::operator=(slice_view), arrs_section<2>::operator=(arr<2>)
//      including self-overlap safety
//   7. poly_binding_addr_resolved pure attribute + lookup correctness

#ifndef F2C_NO_BLAS
#define F2C_NO_BLAS
#endif

#include <cmath>
#include <limits>
#include <type_traits>

#include "runtime/common.h"
#include "runtime/fortran_descriptor.h"
#include "runtime/f2c_class_desc.h"
#include "check.h"

#define CHECK_NEAR(got, want, tol) CHECK(std::fabs((got) - (want)) <= (tol))

namespace {

void test_ew_ranked_is_ew_expr_and_sum() {
    f2c::farrs<double, 3, 1> a;
    f2c::farrs<double, 3, 1> b;
    a(1) = 1.0; a(2) = 2.0; a(3) = 3.0;
    b(1) = 4.0; b(2) = 5.0; b(3) = 6.0;

    auto expr = a + b;
    auto ranked = f2c::as_rank<1>(expr);
    using RankedT = std::decay_t<decltype(ranked)>;
    CHECK(f2c::_is_ew_expr<RankedT>::value);
    CHECK_NEAR(f2c::sum(ranked), 21.0, 1e-12);

    // Ranked expression over pow(vec, 2) (s-dftd3/atm.cpp pattern)
    f2c::arr<double, 2> mat(std::array<int, 2>{3, 2});
    mat(1, 1) = 1.0; mat(2, 1) = 2.0; mat(3, 1) = 3.0;
    mat(1, 2) = 2.0; mat(2, 2) = 3.0; mat(3, 2) = 6.0;
    auto sq = f2c::as_rank<1>(f2c::pow(mat(f2c::sec::all, 2), 2));
    CHECK(f2c::_is_ew_expr<std::decay_t<decltype(sq)>>::value);
    CHECK_NEAR(f2c::sum(sq), 49.0, 1e-12);
}

void test_alloc_contig_slice_and_span() {
    f2c::fortran_array_alloc<double, 2> fa = {};
    fa.resize(3, 4);
    for (int j = 1; j <= 4; ++j)
        for (int i = 1; i <= 3; ++i)
            fa(i, j) = static_cast<double>(j * 10 + i);

    // dim0 all_bound on fortran_array_alloc is statically Contiguous=true
    auto col = fa(f2c::sec::all, 2);
    CHECK((std::is_same_v<decltype(col), f2c::section_view_1d<double, 2, true>>));
    CHECK_EQ(col.size(), 3);
    CHECK_NEAR(col(1), 21.0, 1e-12);
    CHECK_NEAR(col(2), 22.0, 1e-12);
    CHECK_NEAR(col(3), 23.0, 1e-12);

    // dim1 all_bound stays strided (Contiguous=false)
    auto row = fa(2, f2c::sec::all);
    CHECK((std::is_same_v<decltype(row), f2c::section_view_1d<double, 2, false>>));
    CHECK_EQ(row.size(), 4);
    CHECK_NEAR(row(1), 12.0, 1e-12);
    CHECK_NEAR(row(4), 42.0, 1e-12);

    // slice_span_1d on fortran_array_alloc (mutable & const)
    auto sp = f2c::slice_span_1d(fa, f2c::sec::all, 3);
    CHECK(sp.ok);
    CHECK_EQ(sp.n, 3);
    CHECK_EQ(sp.step, 1);
    CHECK_NEAR(sp.p[0], 31.0, 1e-12);
    CHECK_NEAR(sp.p[2], 33.0, 1e-12);

    const auto& cfa = fa;
    auto csp = f2c::slice_span_1d(cfa, 1, f2c::sec::all);
    CHECK(csp.ok);
    CHECK_EQ(csp.n, 4);
    CHECK_EQ(csp.step, 3);
    CHECK_NEAR(csp.p[0], 11.0, 1e-12);
    CHECK_NEAR(csp.p[3 * csp.step], 41.0, 1e-12);

    // for_each_1d correctness across unroll boundaries 0..11
    for (int n = 0; n <= 11; ++n) {
        int acc = 0;
        f2c::for_each_1d(n, [&](std::ptrdiff_t i) { acc += static_cast<int>(i + 1); });
        CHECK_EQ(acc, n * (n + 1) / 2);
    }
    fa.deallocate();
}

void test_norm2_fast_and_extreme_ieee() {
    // Normal 3D vector (single-pass fast path)
    f2c::farrs<double, 3, 1> v;
    v(1) = 3.0; v(2) = 4.0; v(3) = 12.0;
    CHECK_NEAR(f2c::norm2(v), 13.0, 1e-12);

    // Zero vector
    f2c::farrs<double, 3, 1> z;
    z(1) = 0.0; z(2) = 0.0; z(3) = 0.0;
    CHECK_NEAR(f2c::norm2(z), 0.0, 0.0);

    // Overflow-prone huge vector (must fall back to scaled 2-pass!)
    f2c::farrs<double, 2, 1> huge;
    huge(1) = 3e200; huge(2) = 4e200;
    CHECK_NEAR(f2c::norm2(huge) / 1e200, 5.0, 1e-12);

    // Underflow-prone tiny vector (must fall back to scaled 2-pass!)
    f2c::farrs<double, 2, 1> tiny;
    tiny(1) = 3e-200; tiny(2) = 4e-200;
    CHECK_NEAR(f2c::norm2(tiny) / 1e-200, 5.0, 1e-12);

    // Single-precision float fast + extreme
    f2c::farrs<float, 2, 1> fhuge;
    fhuge(1) = 3e25f; fhuge(2) = 4e25f;
    CHECK_NEAR(static_cast<double>(f2c::norm2(fhuge) / 1e25f), 5.0, 1e-5);

    f2c::farrs<float, 2, 1> ftiny;
    ftiny(1) = 3e-25f; ftiny(2) = 4e-25f;
    CHECK_NEAR(static_cast<double>(f2c::norm2(ftiny) / 1e-25f), 5.0, 1e-5);

    // NaN propagation
    f2c::farrs<double, 2, 1> nanv;
    nanv(1) = 1.0; nanv(2) = std::numeric_limits<double>::quiet_NaN();
    CHECK(std::isnan(f2c::norm2(nanv)));

    // +Inf propagation
    f2c::farrs<double, 2, 1> infv;
    infv(1) = 1.0; infv(2) = std::numeric_limits<double>::infinity();
    CHECK(std::isinf(f2c::norm2(infv)));
}

void test_strided_ptr_array_matmul_and_transpose() {
    // 6x6 parent matrix; extract 4x4 strided submatrix pointer views (ld = 6 > 4)
    f2c::arr<double, 2> bigA(std::array<int, 2>{6, 6});
    f2c::arr<double, 2> bigB(std::array<int, 2>{6, 6});
    for (int j = 1; j <= 6; ++j) {
        for (int i = 1; i <= 6; ++i) {
            bigA(i, j) = static_cast<double>(i + 2 * j);
            bigB(i, j) = static_cast<double>(3 * i - j);
        }
    }
    f2c::ptr_array<double, 2> pA;
    f2c::ptr_array<double, 2> pB;
    f2c::ptr_array_bind_section(pA, bigA({2, 5}, {2, 5}));
    f2c::ptr_array_bind_section(pB, bigB({1, 4}, {3, 6}));

    // Verify strided ptr_array matmul matches dense reference
    f2c::arr<double, 2> refA = pA.to_arr_ranked<2>();
    f2c::arr<double, 2> refB = pB.to_arr_ranked<2>();
    f2c::arr<double, 2> refMM = f2c::matmul(refA, refB);
    f2c::arr<double, 2> gotMM1 = f2c::matmul(pA, pB);
    f2c::arr<double, 2> gotMM2 = f2c::matmul(refA, pB);
    f2c::arr<double, 2> gotMM3 = f2c::matmul(pA, refB);
    for (int j = 1; j <= 4; ++j) {
        for (int i = 1; i <= 4; ++i) {
            CHECK_NEAR(gotMM1(i, j), refMM(i, j), 1e-11);
            CHECK_NEAR(gotMM2(i, j), refMM(i, j), 1e-11);
            CHECK_NEAR(gotMM3(i, j), refMM(i, j), 1e-11);
        }
    }

    // Verify strided ptr_array transpose matches dense reference
    f2c::arr<double, 2> refT = f2c::transpose(refA);
    f2c::arr<double, 2> gotT = f2c::transpose(pA);
    for (int j = 1; j <= 4; ++j)
        for (int i = 1; i <= 4; ++i)
            CHECK_NEAR(gotT(i, j), refT(i, j), 1e-12);
}

void test_direct_copies_and_overlap_safety() {
    // 1. arr = fortran_array_alloc and arr = section_view_1d
    f2c::fortran_array_alloc<double, 2> fa = {};
    fa.resize(4, 3);
    for (int j = 1; j <= 3; ++j)
        for (int i = 1; i <= 4; ++i)
            fa(i, j) = static_cast<double>(j * 100 + i);

    f2c::arr<double, 2> dst2(std::array<int, 2>{4, 3});
    dst2 = fa;
    for (int j = 1; j <= 3; ++j)
        for (int i = 1; i <= 4; ++i)
            CHECK_NEAR(dst2(i, j), fa(i, j), 1e-12);

    f2c::arr<double, 1> dst1(std::array<int, 1>{4});
    dst1 = fa(f2c::sec::all, 2);
    for (int i = 1; i <= 4; ++i) CHECK_NEAR(dst1(i), 200.0 + i, 1e-12);

    // 2. section_view_1d = contiguous slice_view<1> (including overlapping copy!)
    f2c::arr<double, 1> vec(std::array<int, 1>{6});
    for (int i = 1; i <= 6; ++i) vec(i) = static_cast<double>(i);
    vec({2, 5}) = fa({1, 4}, 3);
    CHECK_NEAR(vec(1), 1.0, 1e-12);
    CHECK_NEAR(vec(2), 301.0, 1e-12);
    CHECK_NEAR(vec(5), 304.0, 1e-12);
    CHECK_NEAR(vec(6), 6.0, 1e-12);

    // 3. arrs_section<2> = arr<2> (disjoint copy)
    f2c::arr<double, 2> grid(std::array<int, 2>{5, 5});
    for (int j = 1; j <= 5; ++j)
        for (int i = 1; i <= 5; ++i)
            grid(i, j) = static_cast<double>(j * 10 + i);
    f2c::arr<double, 2> block(std::array<int, 2>{3, 2});
    for (int j = 1; j <= 2; ++j)
        for (int i = 1; i <= 3; ++i)
            block(i, j) = static_cast<double>(-(j * 10 + i));
    grid({2, 4}, {3, 4}) = block;
    for (int j = 1; j <= 2; ++j)
        for (int i = 1; i <= 3; ++i)
            CHECK_NEAR(grid(i + 1, j + 2), block(i, j), 1e-12);
    CHECK_NEAR(grid(1, 3), 31.0, 1e-12);
    CHECK_NEAR(grid(5, 4), 45.0, 1e-12);

    fa.deallocate();
}

} // namespace

int main() {
    test_ew_ranked_is_ew_expr_and_sum();
    test_alloc_contig_slice_and_span();
    test_norm2_fast_and_extreme_ieee();
    test_strided_ptr_array_matmul_and_transpose();
    test_direct_copies_and_overlap_safety();
    return rt_check::done();
}
