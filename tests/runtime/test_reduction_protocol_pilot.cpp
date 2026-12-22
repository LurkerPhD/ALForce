#include "runtime/common.h"
#include "check.h"
#include <cmath>
#include <limits>
#include <type_traits>

using namespace f2c;

static bool near(double a, double b, double tol = 1e-12) {
    return std::fabs(a - b) <= tol;
}

struct Item {
    double val;
    double pad;
};

// C++17 detection idiom helpers for negative / rank-contract checks.
template<typename Void, template<typename...> class Op, typename... Args>
struct _detect : std::false_type {};
template<template<typename...> class Op, typename... Args>
struct _detect<std::void_t<Op<Args...>>, Op, Args...> : std::true_type {};
template<template<typename...> class Op, typename... Args>
inline constexpr bool _is_detected_v = _detect<void, Op, Args...>::value;

template<typename A>
using _call_norm2_t = decltype(f2c::norm2(std::declval<const A&>()));
template<typename A, typename M>
using _call_norm2_mask_t = decltype(f2c::norm2(std::declval<const A&>(), std::declval<const M&>()));
template<typename A>
using _call_norm2_dim_t = decltype(f2c::norm2(std::declval<const A&>(), 1));
template<typename A>
using _call_sum_dim_t = decltype(f2c::sum(std::declval<const A&>(), 1));
template<typename A>
using _call_product_dim_t = decltype(f2c::product(std::declval<const A&>(), 1));
template<typename A>
using _call_maxval_t = decltype(f2c::maxval(std::declval<const A&>()));
template<typename A>
using _call_maxval_dim_t = decltype(f2c::maxval(std::declval<const A&>(), 1));
template<typename A>
using _call_minval_t = decltype(f2c::minval(std::declval<const A&>()));
template<typename A>
using _call_minval_dim_t = decltype(f2c::minval(std::declval<const A&>(), 1));

int main() {
    // ── Negative & rank-contract compile-time checks ──
    static_assert(!_is_detected_v<_call_norm2_t, arr<f2c_c8, 1>>);
    static_assert(!_is_detected_v<_call_norm2_t, arr<f2c_c16, 1>>);
    static_assert(!_is_detected_v<_call_norm2_t, arr<int, 1>>);
    static_assert(!_is_detected_v<_call_norm2_mask_t, arr<double, 1>, arr<f2c_l4, 1>>);

    static_assert(!_is_detected_v<_call_maxval_t, arr<f2c_c8, 1>>);
    static_assert(!_is_detected_v<_call_maxval_t, arr<f2c_c16, 1>>);
    static_assert(!_is_detected_v<_call_minval_t, arr<f2c_c8, 1>>);
    static_assert(!_is_detected_v<_call_minval_t, arr<f2c_c16, 1>>);
    static_assert(!_is_detected_v<_call_maxval_t, fortran_array<f2c_c8, 1>>);
    static_assert(!_is_detected_v<_call_maxval_t, fortran_array<f2c_c16, 2>>);
    static_assert(!_is_detected_v<_call_minval_t, fortran_array<f2c_c8, 1>>);
    static_assert(!_is_detected_v<_call_minval_t, fortran_array<f2c_c16, 2>>);

    // Probe A rank gate: dynamic_rank sections and _ew_* nodes over rank-2
    // parents must NOT silently convert to arr<T, 1> and drop rank to scalar!
    using ew2d_t = decltype(std::declval<const arrs_section<double, 2>&>()
                          + std::declval<const arrs_section<double, 2>&>());
    static_assert(f2c_result_rank_v<arrs_section<double, 2>> == dynamic_rank);
    static_assert(f2c_result_rank_v<ew2d_t> == dynamic_rank);
    static_assert(!_is_detected_v<_call_sum_dim_t, arrs_section<double, 2>>);
    static_assert(!_is_detected_v<_call_sum_dim_t, ew2d_t>);
    static_assert(!_is_detected_v<_call_product_dim_t, ew2d_t>);
    static_assert(!_is_detected_v<_call_maxval_dim_t, ew2d_t>);
    static_assert(!_is_detected_v<_call_minval_dim_t, ew2d_t>);
    static_assert(!_is_detected_v<_call_norm2_dim_t, ew2d_t>);
    static_assert(!_is_detected_v<_call_sum_dim_t, ptr_array<double>>);
    static_assert(!_is_detected_v<_call_norm2_dim_t, fortran_array<double, 0>>);

    // ── 1. Probe K: stride-2 arr<double, 1> (logical [3, 4, 5]) ──
    {
        double raw[] = {3.0, 99.0, 4.0, 99.0, 5.0, 99.0};
        arr<double, 1> v(raw, std::array<int, 1>{3}, std::array<int, 1>{1}, 2);
        // Preserve shallow-copy semantics
        arr<double, 1> copy = v;
        copy.flat_elem(0) = 6.0;
        CHECK(near(raw[0], 6.0));
        raw[0] = 3.0;

        CHECK(near(sum(v), 12.0));
        CHECK(near(sum(v, 1), 12.0));
        CHECK(near(norm2(v), std::sqrt(50.0)));
        CHECK(near(norm2(v, 1), std::sqrt(50.0)));
        CHECK(near(product(v), 60.0));
        CHECK(near(product(v, 1), 60.0));
        CHECK(near(maxval(v), 5.0));
        CHECK(near(maxval(v, 1), 5.0));
        CHECK(near(minval(v), 3.0));
        CHECK(near(minval(v, 1), 3.0));

        // Contiguous mask selecting elements 1 and 3 -> [3, 5]
        arr<f2c_l4, 1> mc(3);
        mc(1) = f2c_l4(F2C_LOGICAL_TRUE_4);
        mc(2) = f2c_l4(0);
        mc(3) = f2c_l4(F2C_LOGICAL_TRUE_4);
        CHECK(near(sum(v, mc), 8.0));
        CHECK(near(sum(v, 1, mc), 8.0));
        CHECK(near(product(v, mc), 15.0));
        CHECK(near(product(v, 1, mc), 15.0));
        CHECK(near(maxval(v, mc), 5.0));
        CHECK(near(maxval(v, 1, mc), 5.0));
        CHECK(near(minval(v, mc), 3.0));
        CHECK(near(minval(v, 1, mc), 3.0));

        // Strided mask selecting elements 1 and 2 -> [3, 4]
        f2c_l4 mraw[] = {f2c_l4(F2C_LOGICAL_TRUE_4), f2c_l4(0),
                         f2c_l4(F2C_LOGICAL_TRUE_4), f2c_l4(0),
                         f2c_l4(0), f2c_l4(F2C_LOGICAL_TRUE_4)};
        arr<f2c_l4, 1> ms(mraw, std::array<int, 1>{3}, std::array<int, 1>{1}, 2);
        CHECK(near(sum(v, ms), 7.0));
        CHECK(near(sum(v, 1, ms), 7.0));
        CHECK(near(maxval(v, ms), 4.0));
        CHECK(near(minval(v, ms), 3.0));
    }

    // ── 2. Audit R3: masked maxval/minval on non-contiguous part_ref_view ──
    {
        arr<Item, 1> items(3);
        items(1) = {3.0, 999.0};
        items(2) = {1.0, -999.0};
        items(3) = {4.0, 888.0};
        auto pv = part_ref(items, [](auto& e) -> decltype(auto) { return (e.val); });

        arr<f2c_l4, 1> mask(3);
        mask(1) = f2c_l4(F2C_LOGICAL_TRUE_4);
        mask(2) = f2c_l4(F2C_LOGICAL_TRUE_4);
        mask(3) = f2c_l4(0);
        CHECK(near(sum(pv), 8.0));
        CHECK(near(sum(pv, mask), 4.0));
        CHECK(near(product(pv, mask), 3.0));
        CHECK(near(maxval(pv, mask), 3.0));
        CHECK(near(minval(pv, mask), 1.0));
        CHECK(near(norm2(pv), std::sqrt(26.0)));
        CHECK(near(norm2(pv, 1), std::sqrt(26.0)));
    }

    // ── 3. farrs and farrs_view (incl. norm2(dim) covering 13341030f) ──
    {
        farrs<double, 2, 3, 1, 1> fa;
        double buf[6];
        // col-major: col1=[3,4], col2=[0,5], col3=[6,8]
        const double vals[6] = {3.0, 4.0, 0.0, 5.0, 6.0, 8.0};
        for (int i = 0; i < 6; ++i) { fa.data()[i] = vals[i]; buf[i] = vals[i]; }
        farrs_view<double, 2, 3, 1, 1> fv(buf);

        auto n1 = norm2(fa, 1);
        static_assert(decltype(n1)::_f2c_rank == 1);
        CHECK_EQ(n1.size(), 3);
        CHECK(near(n1(1), 5.0));
        CHECK(near(n1(2), 5.0));
        CHECK(near(n1(3), 10.0));

        auto n2 = norm2(fv, 2);
        CHECK_EQ(n2.size(), 2);
        CHECK(near(n2(1), std::sqrt(45.0)));
        CHECK(near(n2(2), std::sqrt(105.0)));

        CHECK(near(sum(fa), 26.0));
        auto s1 = sum(fv, 1);
        CHECK(near(s1(1), 7.0));
        CHECK(near(s1(2), 5.0));
        CHECK(near(s1(3), 14.0));
        CHECK(near(maxval(fa), 8.0));
        CHECK(near(minval(fv), 0.0));
    }

    // ── 4. fortran_array, slice_view (strided/reversed), _ew_* ──
    {
        double raw[] = {1.0, 2.0, 3.0, 4.0, 5.0, 6.0};
        std::ptrdiff_t ext[] = {2, 3}, lb[] = {1, 1};
        auto d = fortran_array<double, 2>::from_contiguous(raw, ext, lb);
        CHECK(near(sum(d), 21.0));
        auto sd1 = sum(d, 1);
        CHECK(near(sd1(1), 3.0));
        CHECK(near(sd1(2), 7.0));
        CHECK(near(sd1(3), 11.0));
        auto nd2 = norm2(d, 2);
        CHECK(near(nd2(1), std::sqrt(35.0)));
        CHECK(near(nd2(2), std::sqrt(56.0)));

        auto sv_rev = d.slice(range{2, 1, -1}, 2); // [4, 3]
        CHECK(near(sum(sv_rev), 7.0));
        CHECK(near(norm2(sv_rev), 5.0));
        CHECK(near(norm2(sv_rev, 1), 5.0));
        CHECK(near(product(sv_rev), 12.0));
        CHECK(near(maxval(sv_rev), 4.0));
        CHECK(near(minval(sv_rev), 3.0));

        auto sv_ew = d.slice(all_bound{}, 1) + d.slice(all_bound{}, 2); // [4, 6]
        CHECK(near(sum(sv_ew), 10.0));
        CHECK(near(sum(sv_ew, 1), 10.0));
        CHECK(near(norm2(sv_ew), std::sqrt(52.0)));
        CHECK(near(norm2(sv_ew, 1), std::sqrt(52.0)));

        auto sv2d = d.slice(range{1, 2, 1}, range{1, 3, 2}); // col1=[1,2], col3=[5,6]
        auto s2d = sum(sv2d, 1);
        CHECK_EQ(s2d.size(), 2);
        CHECK(near(s2d(1), 3.0));
        CHECK(near(s2d(2), 11.0));
    }

    // ── 5. arrs_section & _ew_* rank-preserving DIM reduction (Probe A) ──
    {
        double raw[] = {1.0, 2.0, 3.0, 4.0, 5.0, 6.0};
        int off[] = {0, 0}, step[] = {1, 2}, cnt[] = {2, 3}, ext[] = {2, 3};
        arrs_section<double, 2> sec(raw, off, step, cnt, ext);
        auto expr = sec + sec; // col1=[2,4], col2=[6,8], col3=[10,12]
        CHECK(near(sum(expr), 42.0));
        auto s1 = sum(expr.to_arr_ranked<2>(), 1);
        static_assert(decltype(s1)::_f2c_rank == 1);
        CHECK_EQ(s1.size(), 3);
        CHECK(near(s1(1), 6.0));
        CHECK(near(s1(2), 14.0));
        CHECK(near(s1(3), 22.0));
        auto n1 = norm2(expr.to_arr_ranked<2>(), 1);
        CHECK_EQ(n1.size(), 3);
        CHECK(near(n1(1), std::sqrt(20.0)));
        CHECK(near(n1(2), 10.0));
        CHECK(near(n1(3), std::sqrt(244.0)));
    }

    // ── 6. implied_do (whole & DIM=1) ──
    {
        auto gen = ido(1, 4, 1, [](int i) { return static_cast<double>(i); });
        CHECK(near(sum(gen), 10.0));
        CHECK(near(sum(gen, 1), 10.0));
        CHECK(near(product(gen), 24.0));
        CHECK(near(maxval(gen), 4.0));
        CHECK(near(minval(gen), 1.0));
        CHECK(near(norm2(gen), std::sqrt(30.0)));
        CHECK(near(norm2(gen, 1), std::sqrt(30.0)));
    }

    // ── 7. Edge semantics: empty, all-false mask, NaN, overflow-free norm2 ──
    {
        arr<double, 1> ed(0);
        arr<int, 1> ei(0);
        CHECK(near(sum(ed), 0.0));
        CHECK(near(product(ed), 1.0));
        CHECK(near(norm2(ed), 0.0));
        CHECK_EQ(maxval(ed), std::numeric_limits<double>::lowest());
        CHECK_EQ(minval(ed), std::numeric_limits<double>::max());
        CHECK_EQ(maxval(ei), std::numeric_limits<int>::lowest());
        CHECK_EQ(minval(ei), std::numeric_limits<int>::max());

        arr<double, 1> vals(3);
        vals(1) = 1.0; vals(2) = -2.0; vals(3) = 5.0;
        arr<f2c_l4, 1> mf(3);
        mf(1) = f2c_l4(0); mf(2) = f2c_l4(0); mf(3) = f2c_l4(0);
        CHECK(near(sum(vals, false), 0.0));
        CHECK(near(sum(vals, mf), 0.0));
        CHECK(near(product(vals, false), 1.0));
        CHECK_EQ(maxval(vals, false), std::numeric_limits<double>::lowest());
        CHECK_EQ(minval(vals, mf), std::numeric_limits<double>::max());

        const double qnan = std::numeric_limits<double>::quiet_NaN();
        arr<double, 1> nans(3);
        nans(1) = qnan; nans(2) = -1.0; nans(3) = 2.0;
        CHECK(near(maxval(nans), 2.0));
        CHECK(near(minval(nans), -1.0));
        nans(2) = qnan; nans(3) = qnan;
        CHECK(std::isnan(maxval(nans)));
        CHECK(std::isnan(minval(nans)));

        arr<double, 1> huge(2);
        huge(1) = 3e200; huge(2) = 4e200;
        CHECK(near(norm2(huge), 5e200, 1e188));
        CHECK(near(norm2(huge, 1), 5e200, 1e188));
    }

    // ── 8. Complex sum & product (legal) ──
    {
        arr<f2c_c16, 1> c(2);
        c(1) = f2c_c16{1.0, 2.0};
        c(2) = f2c_c16{3.0, -1.0};
        auto cs = sum(c);
        auto cp = product(c);
        CHECK(near(cs.r, 4.0) && near(cs.i, 1.0));
        CHECK(near(cp.r, 5.0) && near(cp.i, 5.0));
    }

    return rt_check::done();
}
