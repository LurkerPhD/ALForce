#include "runtime/common.h"
#include "check.h"
#include <cmath>
#include <type_traits>

using namespace f2c;

static bool near(double a, double b, double tol = 1e-12) {
    return std::fabs(a - b) <= tol;
}

template<typename Void, template<typename...> class Op, typename... Args>
struct _detect : std::false_type {};
template<template<typename...> class Op, typename... Args>
struct _detect<std::void_t<Op<Args...>>, Op, Args...> : std::true_type {};
template<template<typename...> class Op, typename... Args>
inline constexpr bool _is_detected_v = _detect<void, Op, Args...>::value;

template<typename A> using _call_iall_t = decltype(f2c::iall(std::declval<const A&>()));
template<typename A> using _call_iany_t = decltype(f2c::iany(std::declval<const A&>()));
template<typename A> using _call_iparity_t = decltype(f2c::iparity(std::declval<const A&>()));
template<typename A> using _call_iall_dim_t = decltype(f2c::iall(std::declval<const A&>(), 1));
template<typename A> using _call_iany_dim_t = decltype(f2c::iany(std::declval<const A&>(), 1));
template<typename A> using _call_iparity_dim_t = decltype(f2c::iparity(std::declval<const A&>(), 1));

template<typename A> using _call_any_t = decltype(f2c::any(std::declval<const A&>()));
template<typename A> using _call_all_t = decltype(f2c::all(std::declval<const A&>()));
template<typename A> using _call_count_t = decltype(f2c::count(std::declval<const A&>()));
template<typename A> using _call_parity_t = decltype(f2c::parity(std::declval<const A&>()));
template<typename A> using _call_any_dim_t = decltype(f2c::any(std::declval<const A&>(), 1));
template<typename A> using _call_all_dim_t = decltype(f2c::all(std::declval<const A&>(), 1));
template<typename A> using _call_count_dim_t = decltype(f2c::count(std::declval<const A&>(), 1));
template<typename A> using _call_parity_dim_t = decltype(f2c::parity(std::declval<const A&>(), 1));

template<typename A, typename B>
using _call_dot_t = decltype(f2c::dot_product(std::declval<const A&>(), std::declval<const B&>()));
template<typename A>
using _call_spread_t = decltype(f2c::spread(std::declval<const A&>(), 1, 2));

struct FlagItem {
    f2c_l4 flag;
    int pad;
};

int main() {
    // ── Negative SFINAE & dynamic_rank guards ──
    static_assert(!_is_detected_v<_call_iall_t, arr<double, 1>>);
    static_assert(!_is_detected_v<_call_iany_t, arr<f2c_c8, 1>>);
    static_assert(!_is_detected_v<_call_iparity_t, arr<bool, 1>>);
    static_assert(!_is_detected_v<_call_any_t, arr<int, 1>>);
    static_assert(!_is_detected_v<_call_all_t, arr<double, 1>>);
    static_assert(!_is_detected_v<_call_count_t, arr<int, 1>>);
    static_assert(!_is_detected_v<_call_parity_t, arr<double, 1>>);
    static_assert(!_is_detected_v<_call_dot_t, arr<f2c_l4, 1>, arr<double, 1>>);

    static_assert(!_is_detected_v<_call_iall_dim_t, arrs_section<int, 2>>);
    static_assert(!_is_detected_v<_call_iany_dim_t, ptr_array<int>>);
    static_assert(!_is_detected_v<_call_iparity_dim_t, fortran_array<int, 0>>);
    static_assert(!_is_detected_v<_call_any_dim_t, arrs_section<f2c_l4, 2>>);
    static_assert(!_is_detected_v<_call_all_dim_t, ptr_array<f2c_l4>>);
    static_assert(!_is_detected_v<_call_count_dim_t, fortran_array<f2c_l4, 0>>);
    static_assert(!_is_detected_v<_call_parity_dim_t, arrs_section<f2c_l4, 2>>);
    static_assert(!_is_detected_v<_call_spread_t, arrs_section<double, 2>>);
    static_assert(!_is_detected_v<_call_spread_t, ptr_array<double>>);

    // ── 1. iall / iany / iparity on strided arr, farrs, fortran_array, slice_view, implied_do ──
    {
        int raw[] = {0b111, 0b000, 0b101, 0b000, 0b011};
        arr<int, 1> v(raw, std::array<int, 1>{3}, std::array<int, 1>{1}, 2);
        CHECK_EQ(iall(v), 0b001);
        CHECK_EQ(iall(v, 1), 0b001);
        CHECK_EQ(iany(v), 0b111);
        CHECK_EQ(iany(v, 1), 0b111);
        CHECK_EQ(iparity(v), 0b111 ^ 0b101 ^ 0b011);
        CHECK_EQ(iparity(v, 1), 0b111 ^ 0b101 ^ 0b011);

        arr<f2c_l4, 1> m(3);
        m(1) = f2c_l4(F2C_LOGICAL_TRUE_4);
        m(2) = f2c_l4(0);
        m(3) = f2c_l4(F2C_LOGICAL_TRUE_4);
        CHECK_EQ(iall(v, m), 0b011);
        CHECK_EQ(iany(v, m), 0b111);
        CHECK_EQ(iparity(v, m), 0b100);
        CHECK_EQ(iall(v, false), -1);
        CHECK_EQ(iany(v, false), 0);
        CHECK_EQ(iparity(v, false), 0);

        farrs<int, 2, 2, 1, 1> fa;
        fa.data()[0] = 0b110; fa.data()[1] = 0b100;
        fa.data()[2] = 0b011; fa.data()[3] = 0b001;
        auto ia1 = iall(fa, 1);
        auto io2 = iany(fa, 2);
        auto ip1 = iparity(fa, 1);
        CHECK_EQ(ia1(1), 0b100);
        CHECK_EQ(ia1(2), 0b001);
        CHECK_EQ(io2(1), 0b111);
        CHECK_EQ(io2(2), 0b101);
        CHECK_EQ(ip1(1), 0b010);
        CHECK_EQ(ip1(2), 0b010);

        auto gen = ido(1, 3, 1, [](int i) { return i == 1 ? 0b110 : (i == 2 ? 0b011 : 0b010); });
        CHECK_EQ(iall(gen), 0b010);
        CHECK_EQ(iany(gen), 0b111);
        CHECK_EQ(iparity(gen), 0b110 ^ 0b011 ^ 0b010);
        CHECK_EQ(iall({0b111, 0b101}), 0b101);
        CHECK_EQ(iany({0b100, 0b001}, 1), 0b101);
    }

    // ── 2. any / all / count / parity on strided arr, part_ref_view, farrs, fortran_array, slice_view ──
    {
        f2c_l4 raw[] = {f2c_l4(F2C_LOGICAL_TRUE_4), f2c_l4(0),
                        f2c_l4(F2C_LOGICAL_TRUE_4), f2c_l4(0),
                        f2c_l4(F2C_LOGICAL_TRUE_4)};
        arr<f2c_l4, 1> v(raw, std::array<int, 1>{3}, std::array<int, 1>{1}, 2);
        CHECK(static_cast<bool>(any(v)));
        CHECK(static_cast<bool>(all(v)));
        CHECK_EQ(count(v), 3);
        CHECK(static_cast<bool>(parity(v)));
        CHECK(static_cast<bool>(all(v, 1)));
        CHECK_EQ(count(v, 1), 3);
        CHECK(static_cast<bool>(parity(v, 1)));

        arr<FlagItem, 1> items(3);
        items(1) = {f2c_l4(F2C_LOGICAL_TRUE_4), 0};
        items(2) = {f2c_l4(0), 1};
        items(3) = {f2c_l4(F2C_LOGICAL_TRUE_4), 0};
        auto pv = part_ref(items, [](auto& e) -> decltype(auto) { return (e.flag); });
        CHECK(static_cast<bool>(any(pv)));
        CHECK(!static_cast<bool>(all(pv)));
        CHECK_EQ(count(pv), 2);
        CHECK(!static_cast<bool>(parity(pv)));

        f2c_l4 mraw[] = {f2c_l4(F2C_LOGICAL_TRUE_4), f2c_l4(0),
                         f2c_l4(0), f2c_l4(F2C_LOGICAL_TRUE_4)};
        std::ptrdiff_t ext[] = {2, 2}, lb[] = {1, 1};
        auto fd = fortran_array<f2c_l4, 2>::from_contiguous(mraw, ext, lb);
        CHECK(static_cast<bool>(any(fd)));
        CHECK(!static_cast<bool>(all(fd)));
        CHECK_EQ(count(fd), 2);
        CHECK(!static_cast<bool>(parity(fd)));
        auto c1 = count(fd, 1);
        CHECK_EQ(c1(1), 1);
        CHECK_EQ(c1(2), 1);
        auto p2 = parity(fd, 2);
        CHECK(static_cast<bool>(p2(1)));
        CHECK(static_cast<bool>(p2(2)));
        auto sv = fd.slice(all_bound{}, 1);
        CHECK(static_cast<bool>(any(sv)));
        CHECK(!static_cast<bool>(all(sv)));
        CHECK_EQ(count(sv), 1);
        CHECK(static_cast<bool>(parity(sv)));
    }

    // ── 3. dot_product: strided arr, complex (conjugate LHS), logical, fortran_array, slice_view, _ew_* ──
    {
        double ra[] = {1.0, 99.0, 2.0, 99.0, 3.0};
        double rb[] = {4.0, -99.0, 5.0, -99.0, 6.0};
        arr<double, 1> va(ra, std::array<int, 1>{3}, std::array<int, 1>{1}, 2);
        arr<double, 1> vb(rb, std::array<int, 1>{3}, std::array<int, 1>{1}, 2);
        CHECK(near(dot_product(va, vb), 32.0));

        arr<f2c_c16, 1> ca(2), cb(2);
        ca(1) = f2c_c16{1.0, 2.0};
        ca(2) = f2c_c16{3.0, -1.0};
        cb(1) = f2c_c16{2.0, 1.0};
        cb(2) = f2c_c16{-1.0, 4.0};
        // conj(1+2i)*(2+i) + conj(3-i)*(-1+4i) = (4-3i) + (-7+11i) = (-3+8i)
        auto cd = dot_product(ca, cb);
        CHECK(near(cd.r, -3.0) && near(cd.i, 8.0));

        arr<f2c_l4, 1> la(2), lb(2);
        la(1) = f2c_l4(F2C_LOGICAL_TRUE_4); la(2) = f2c_l4(0);
        lb(1) = f2c_l4(0); lb(2) = f2c_l4(F2C_LOGICAL_TRUE_4);
        CHECK(!static_cast<bool>(dot_product(la, lb)));
        lb(1) = f2c_l4(F2C_LOGICAL_TRUE_4);
        CHECK(static_cast<bool>(dot_product(la, lb)));

        // Verify zero ambiguity on fortran_array and slice_view pairs
        double d1[] = {1.0, 2.0, 3.0, 4.0};
        std::ptrdiff_t ext[] = {2, 2}, lb1[] = {1, 1};
        auto fd = fortran_array<double, 2>::from_contiguous(d1, ext, lb1);
        CHECK(near(dot_product(fd.slice(all_bound{}, 1), fd.slice(all_bound{}, 2)), 11.0));
        auto e1 = fd.slice(all_bound{}, 1) * 2.0;
        CHECK(near(dot_product(e1, vb), 2.0 * 4.0 + 4.0 * 5.0));

        double fa_buf[] = {1.0, 2.0}, fb_buf[] = {3.0, 4.0};
        std::ptrdiff_t e1d[] = {2}, l1d[] = {1};
        auto da = fortran_array<double, 1>::from_contiguous(fa_buf, e1d, l1d);
        auto db = fortran_array<double, 1>::from_contiguous(fb_buf, e1d, l1d);
        CHECK(near(dot_product(da, db), 11.0));
    }

    // ── 4. transpose: arr, farrs, fortran_array, slice_view, arrs_section<T, 2> ──
    {
        double raw[] = {1.0, 2.0, 3.0, 4.0, 5.0, 6.0};
        farrs_view<double, 2, 3, 1, 1> fv(raw);
        auto tfv = transpose(fv);
        static_assert(decltype(tfv)::_f2c_rank == 2);
        CHECK_EQ(tfv.extent(0), 3);
        CHECK_EQ(tfv.extent(1), 2);
        CHECK(near(tfv(1, 1), 1.0));
        CHECK(near(tfv(1, 2), 2.0));
        CHECK(near(tfv(3, 1), 5.0));
        CHECK(near(tfv(3, 2), 6.0));

        int off[] = {0, 0}, step[] = {1, 2}, cnt[] = {2, 3}, ext[] = {2, 3};
        arrs_section<double, 2> sec(raw, off, step, cnt, ext);
        auto ts = transpose(sec);
        CHECK_EQ(ts.extent(0), 3);
        CHECK_EQ(ts.extent(1), 2);
        CHECK(near(ts(2, 1), 3.0));
        CHECK(near(ts(2, 2), 4.0));

        std::ptrdiff_t dext[] = {2, 3}, dlb[] = {1, 1};
        auto fd = fortran_array<double, 2>::from_contiguous(raw, dext, dlb);
        auto sv2 = fd.slice(range{1, 2, 1}, range{1, 3, 2}); // (2,2): [1,2;5,6]
        auto tsv = transpose(sv2);
        CHECK_EQ(tsv.extent(0), 2);
        CHECK_EQ(tsv.extent(1), 2);
        CHECK(near(tsv(1, 2), 2.0));
        CHECK(near(tsv(2, 1), 5.0));
    }

    // ── 5. spread: stride-2 arr, farrs, slice_view, scalar, char literal ──
    {
        double raw[] = {10.0, 99.0, 20.0, 99.0, 30.0};
        arr<double, 1> v(raw, std::array<int, 1>{3}, std::array<int, 1>{1}, 2);
        auto sp = spread(v, 2, 2); // (3, 2)
        static_assert(decltype(sp)::_f2c_rank == 2);
        CHECK_EQ(sp.extent(0), 3);
        CHECK_EQ(sp.extent(1), 2);
        CHECK(near(sp(1, 1), 10.0) && near(sp(1, 2), 10.0));
        CHECK(near(sp(2, 1), 20.0) && near(sp(3, 2), 30.0));

        farrs<int, 2, 1> fa;
        fa.data()[0] = 7; fa.data()[1] = 8;
        auto sfa = spread(fa, 1, 3); // (3, 2)
        CHECK_EQ(sfa.extent(0), 3);
        CHECK_EQ(sfa.extent(1), 2);
        CHECK_EQ(sfa(3, 1), 7);
        CHECK_EQ(sfa(2, 2), 8);

        auto ssc = spread(5, 1, 4);
        CHECK_EQ(ssc.extent(0), 4);
        CHECK_EQ(ssc(4), 5);

        auto sch = spread("ab", 1, 3);
        CHECK_EQ(sch.extent(0), 3);
        CHECK(sch(2) == fstring<2>("ab"));

        double d1[] = {1.0, 2.0, 3.0, 4.0};
        std::ptrdiff_t ext[] = {2, 2}, lb[] = {1, 1};
        auto fd = fortran_array<double, 2>::from_contiguous(d1, ext, lb);
        auto ssv = spread(fd.slice(all_bound{}, 2), 1, 2); // (2, 2)
        CHECK(near(ssv(1, 1), 3.0) && near(ssv(2, 2), 4.0));
    }

    return rt_check::done();
}
