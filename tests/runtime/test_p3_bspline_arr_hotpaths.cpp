// Runtime contract test for P3 bspline_fortran hot paths in array_v2.h:
//   1. dyn_view::operator()(sec::all, i2, ..., iR) returns compact 16-byte
//      contiguous section_view_1d<T, R, true> (instead of 108B arrs_section)
//      for 1D, 2D, 3D, and 5D views (both 1-based and custom lower bounds),
//      while mixed/non-column open-tag slices still work via arrs_section.
//   2. arr(D... dims) preserves uninitialized construction (matching gfortran
//      default without -finit-local-zero) while explicit zero-fill ctors
//      arr(n, T{}) and arr({d1, d2}, T{}) still zero-initialize (--finit-local-zero).
//   3. arr::operator()(int) preserves negative-index and zero-extent nullptr
//      sink safety (gap_module_auto_array_modvar_dim) via cold _oob_sink().
//
// Compiles & passes cleanly under BOTH g++ and clang++ with
// -std=c++17 -O2 -Wall -Wextra -Werror under both F2C_ABI_GFORTRAN and
// F2C_ABI_IFORT.
#include "runtime/common.h"
#include "runtime/array_intrinsics_v2.h"
#include "check.h"

#include <array>
#include <cmath>
#include <cstddef>
#include <type_traits>
#include <vector>

namespace {

using namespace f2c;

bool near_r8(double a, double b, double tol = 1e-12) {
    return std::fabs(a - b) <= tol;
}

void test_dyn_view_all_bound_column_slice() {
    // 5D dyn_view: w5(sec::all, k, q, r, s) in db6val_default
    constexpr int d1 = 4, d2 = 2, d3 = 2, d4 = 2, d5 = 2;
    std::vector<double> buf5(d1 * d2 * d3 * d4 * d5, 0.0);
    auto w5 = f2c::view<double>(buf5.data(), d1, d2, d3, d4, d5);
    for (int i5 = 1; i5 <= d5; ++i5)
        for (int i4 = 1; i4 <= d4; ++i4)
            for (int i3 = 1; i3 <= d3; ++i3)
                for (int i2 = 1; i2 <= d2; ++i2)
                    for (int i1 = 1; i1 <= d1; ++i1)
                        w5(i1, i2, i3, i4, i5) =
                            i1 + 10.0 * i2 + 100.0 * i3 + 1000.0 * i4 + 10000.0 * i5;

    auto col5 = w5(sec::all, 2, 1, 2, 1);
    CHECK((std::is_same_v<decltype(col5), section_view_1d<double, 5, true>>));
    CHECK(sizeof(col5) <= 16);
    CHECK_EQ(col5.size(), d1);
    CHECK(col5.contiguous());
    arr<double, 1> by(4);
    by(1) = 0.25; by(2) = 0.5; by(3) = 0.75; by(4) = 1.0;
    double want = 0.0;
    for (int i1 = 1; i1 <= d1; ++i1) want += by(i1) * w5(i1, 2, 1, 2, 1);
    CHECK(near_r8(f2c::dot_product(by, col5), want));

    // Write-through via returned section_view_1d
    col5(3) = -77.5;
    CHECK(near_r8(w5(3, 2, 1, 2, 1), -77.5));

    // 2D dyn_view: w2(sec::all, k) and row w2(j, sec::all)
    double buf2[12];
    for (int i = 0; i < 12; ++i) buf2[i] = static_cast<double>(i + 1);
    auto w2 = f2c::view<double>(buf2, 4, 3);
    auto col2 = w2(sec::all, 2);
    CHECK((std::is_same_v<decltype(col2), section_view_1d<double, 2, true>>));
    CHECK(sizeof(col2) <= 16);
    CHECK_EQ(col2.size(), 4);
    CHECK(near_r8(col2(1), 5.0));
    CHECK(near_r8(col2(4), 8.0));

    // Non-column open-tag slice w2(2, sec::all) still works via arrs_section
    auto row2 = w2(2, sec::all);
    CHECK_EQ(row2.size(), 3);
    CHECK(near_r8(row2.flat_elem(0), 2.0));
    CHECK(near_r8(row2.flat_elem(1), 6.0));
    CHECK(near_r8(row2.flat_elem(2), 10.0));

    // 1D dyn_view: w1(sec::all)
    auto w1 = f2c::view<double>(buf2, 4);
    auto all1 = w1(sec::all);
    CHECK((std::is_same_v<decltype(all1), section_view_1d<double, 1, true>>));
    CHECK_EQ(all1.size(), 4);
    CHECK(near_r8(all1(3), 3.0));

    // Custom lower-bound 3D dyn_view: w3(sec::all, j, k)
    auto w3 = f2c::view_lb<double>(buf2, std::array<int, 3>{2, 2, 3}, std::array<int, 3>{0, -1, 5});
    auto col3 = w3(sec::all, 0, 6);
    CHECK((std::is_same_v<decltype(col3), section_view_1d<double, 3, true>>));
    CHECK_EQ(col3.size(), 2);
    CHECK(near_r8(col3(1), w3(0, 0, 6)));
    CHECK(near_r8(col3(2), w3(1, 0, 6)));
}

void test_arr_fill_ctors_and_oob_sink() {
    // Explicit --finit-local-zero fill constructors MUST zero-initialize
    arr<double, 1> z1(8, double{});
    for (int i = 1; i <= 8; ++i) CHECK_EQ(z1(i), 0.0);

    arr<double, 2> z2(std::array<int, 2>{3, 4}, double{});
    for (int j = 1; j <= 4; ++j)
        for (int i = 1; i <= 3; ++i)
            CHECK_EQ(z2(i, j), 0.0);

    // Uninitialized variadic ctor works for normal write-then-read
    arr<double, 1> a1(4);
    CHECK_EQ(a1.size(), 4);
    for (int i = 1; i <= 4; ++i) a1(i) = static_cast<double>(i * 5);
    for (int i = 1; i <= 4; ++i) CHECK_EQ(a1(i), static_cast<double>(i * 5));

    // Negative-index and zero-extent nullptr sink safety (no crash / UB)
    a1(-1) = 123.0;
    CHECK_EQ(a1(1), 5.0);
    arr<double, 1> empty(0);
    CHECK_EQ(empty.size(), 0);
    empty(1) = 456.0;
    const arr<double, 1>& cempty = empty;
    (void)cempty(1);

    // 64-bit index overload on owning & strided view arr
    double raw[6] = {10, 20, 30, 40, 50, 60};
    arr<double, 1> strided(raw, std::array<int, 1>{3}, std::array<int, 1>{1}, 2);
    CHECK(!strided.contiguous());
    CHECK_EQ(strided(static_cast<std::ptrdiff_t>(2)), 30.0);
    CHECK_EQ(strided(3), 50.0);
}

} // namespace

int main() {
    test_dyn_view_all_bound_column_slice();
    test_arr_fill_ctors_and_oob_sink();
    return rt_check::done();
}
