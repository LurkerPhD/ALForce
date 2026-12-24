// Track 4b probe: verify array_traits<A>::value_policy drives f2c::value_of<Rank>
// without any _value_of_flattens_to_rank1 whitelist:
//   - arrs_section, _ew_sec, _ew_bin, _ew_neg (materialize_at_rank) preserve
//     rank 2 shape (3, 2) and exact column-major element order.
//   - arr_accum_section (materialize_own_rank) preserves rank 2 shape (3, 2).
//   - fortran_array::slice_view and ptr_array (borrow_or_copy) preserve
//     backing storage, non-contiguity, strides, and write-through aliasing.

#include "runtime/common.h"
#include "check.h"

#include <array>
#include <cmath>
#include <type_traits>

using namespace f2c;

static bool near(double a, double b) {
    return std::fabs(a - b) < 1e-12;
}

int main() {
    // Prepare a 4x3 column-major matrix so a (3, 2) section is non-contiguous.
    farrs<double, 4, 3, 1, 1> fa{};
    arr<double, 2> oa(4, 3);
    for (int j = 1; j <= 3; ++j) {
        for (int i = 1; i <= 4; ++i) {
            double v = 10.0 * j + i;
            fa(i, j) = v;
            oa(i, j) = v;
        }
    }

    auto fa_sec = fa({1, 3}, {1, 2});
    auto ew_sec = oa({1, 3}, {1, 2}) * 1.0;
    auto ew_bin = fa_sec + 1.0;
    auto ew_neg = -fa_sec;

    arr<double, 2> base(3, 2);
    arr<double, 3> src(3, 2, 2);
    for (int j = 1; j <= 2; ++j) {
        for (int i = 1; i <= 3; ++i) {
            base(i, j) = 100.0 + 10.0 * j + i;
            src(i, j, 2) = 10.0 * j + i;
        }
    }
    auto accum = base + src(sec::all, sec::all, 2) * 0.5;

    // ── 1. Static value_policy assertions ──
    static_assert(f2c_value_policy_v<decltype(fa_sec)> == array_value_policy::materialize_at_rank);
    static_assert(f2c_value_policy_v<decltype(ew_sec)> == array_value_policy::materialize_at_rank);
    static_assert(f2c_value_policy_v<decltype(ew_bin)> == array_value_policy::materialize_at_rank);
    static_assert(f2c_value_policy_v<decltype(ew_neg)> == array_value_policy::materialize_at_rank);
    static_assert(f2c_value_policy_v<decltype(accum)> == array_value_policy::materialize_own_rank);
    static_assert(f2c_value_policy_v<arr<double, 2>> == array_value_policy::borrow_or_copy);
    static_assert(f2c_value_policy_v<ptr_array<double, 2>> == array_value_policy::borrow_or_copy);
    static_assert(f2c_value_policy_v<fortran_array<double, 2>::slice_view<2>>
                  == array_value_policy::borrow_or_copy);

    // ── 2. All 4 materialize_at_rank types keep rank 2 shape (3, 2) ──
    auto m_fa = value_of<2>(fa_sec);
    auto m_sec = value_of<2>(ew_sec);
    auto m_bin = value_of<2>(ew_bin);
    auto m_neg = value_of<2>(ew_neg);
    static_assert(std::is_same_v<decltype(m_fa), arr<double, 2>>);
    static_assert(std::is_same_v<decltype(m_sec), arr<double, 2>>);
    static_assert(std::is_same_v<decltype(m_bin), arr<double, 2>>);
    static_assert(std::is_same_v<decltype(m_neg), arr<double, 2>>);

    CHECK_EQ(m_fa.extent(0), 3);
    CHECK_EQ(m_fa.extent(1), 2);
    CHECK_EQ(m_sec.extent(0), 3);
    CHECK_EQ(m_sec.extent(1), 2);
    CHECK_EQ(m_bin.extent(0), 3);
    CHECK_EQ(m_bin.extent(1), 2);
    CHECK_EQ(m_neg.extent(0), 3);
    CHECK_EQ(m_neg.extent(1), 2);
    for (int j = 1; j <= 2; ++j) {
        for (int i = 1; i <= 3; ++i) {
            double want = 10.0 * j + i;
            CHECK(near(m_fa(i, j), want));
            CHECK(near(m_sec(i, j), want));
            CHECK(near(m_bin(i, j), want + 1.0));
            CHECK(near(m_neg(i, j), -want));
        }
    }

    // ── 3. arr_accum_section preserves its own rank 2 shape (3, 2) ──
    auto m_acc = value_of<2>(accum);
    static_assert(std::is_same_v<decltype(m_acc), arr<double, 2>>);
    CHECK_EQ(m_acc.extent(0), 3);
    CHECK_EQ(m_acc.extent(1), 2);
    for (int j = 1; j <= 2; ++j) {
        for (int i = 1; i <= 3; ++i) {
            double want = (100.0 + 10.0 * j + i) + 0.5 * (10.0 * j + i);
            CHECK(near(m_acc(i, j), want));
        }
    }

    // ── 4. borrow_or_copy views preserve strides, non-contiguity, write-through ──
    double raw[12];
    for (int j = 0; j < 3; ++j)
        for (int i = 0; i < 4; ++i)
            raw[j * 4 + i] = 10.0 * (j + 1) + (i + 1);
    ptrdiff_t exts[2] = {4, 3};
    ptrdiff_t lbs[2] = {1, 1};
    auto fd = fortran_array<double, 2>::from_contiguous(raw, exts, lbs);
    auto sv = fd.slice(range{1, 3, 1}, range{1, 2, 1});
    auto bv = value_of<2>(sv);
    CHECK(!bv.contiguous());
    CHECK_EQ(bv.extent(0), 3);
    CHECK_EQ(bv.extent(1), 2);
    bv(2, 2) = 777.0;
    CHECK(near(raw[1 * 4 + 1], 777.0));

    ptr_array<double, 2> pa{};
    ptr_array_bind_section(pa, sv);
    auto bp = value_of<2>(pa);
    CHECK(!bp.contiguous());
    CHECK_EQ(bp.extent(0), 3);
    CHECK_EQ(bp.extent(1), 2);
    bp(3, 1) = 888.0;
    CHECK(near(raw[2], 888.0));

    return rt_check::done();
}
