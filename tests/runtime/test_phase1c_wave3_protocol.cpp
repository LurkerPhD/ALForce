#include "runtime/common.h"
#include "check.h"
#include <array>
#include <cmath>
#include <type_traits>
#include <vector>

using namespace f2c;

template<typename Void, template<typename...> class Op, typename... Args>
struct _detect : std::false_type {};
template<template<typename...> class Op, typename... Args>
struct _detect<std::void_t<Op<Args...>>, Op, Args...> : std::true_type {};
template<template<typename...> class Op, typename... Args>
inline constexpr bool _is_detected_v = _detect<void, Op, Args...>::value;

template<typename A> using _call_maxloc_t = decltype(f2c::maxloc(std::declval<const A&>()));
template<typename A> using _call_minloc_t = decltype(f2c::minloc(std::declval<const A&>()));
template<typename A> using _call_maxloc_dim_t = decltype(f2c::maxloc(std::declval<const A&>(), 1));
template<typename A> using _call_minloc_dim_t = decltype(f2c::minloc(std::declval<const A&>(), 1));
template<typename A> using _call_findloc_dim_t = decltype(f2c::findloc(std::declval<const A&>(), 1, 1));
template<typename V, typename M, typename F>
using _call_unpack_t = decltype(f2c::unpack(std::declval<const V&>(), std::declval<const M&>(), std::declval<const F&>()));
template<typename A, typename I>
using _call_vs_t = decltype(f2c::vector_subscript(std::declval<const A&>(), std::declval<const I&>()));

struct ValItem {
    int val;
    int pad;
};

int main() {
    // ── Negative SFINAE & dynamic_rank guards ──
    static_assert(!_is_detected_v<_call_maxloc_t, arr<f2c_c8, 1>>);
    static_assert(!_is_detected_v<_call_minloc_t, arr<f2c_l4, 1>>);
    static_assert(!_is_detected_v<_call_maxloc_dim_t, arrs_section<int, 2>>);
    static_assert(!_is_detected_v<_call_minloc_dim_t, ptr_array<int>>);
    static_assert(!_is_detected_v<_call_maxloc_dim_t, fortran_array<int, 0>>);
    static_assert(!_is_detected_v<_call_findloc_dim_t, arrs_section<int, 2>>);
    static_assert(!_is_detected_v<_call_findloc_dim_t, ptr_array<int>>);
    static_assert(!_is_detected_v<_call_findloc_dim_t, fortran_array<int, 0>>);
    static_assert(!_is_detected_v<_call_unpack_t, arr<int, 1>, arrs_section<f2c_l4, 2>, arr<int, 2>>);
    static_assert(!_is_detected_v<_call_unpack_t, arr<int, 1>, ptr_array<f2c_l4>, int>);
    static_assert(!_is_detected_v<_call_vs_t, arr<int, 1>, arr<double, 1>>);
    static_assert(!_is_detected_v<_call_vs_t, arr<int, 1>, arr<f2c_l4, 1>>);
    static_assert(!_is_detected_v<_call_vs_t, arr<int, 1>, arr<bool, 1>>);
    static_assert(!_is_detected_v<_call_vs_t, arr<int, 1>, arr<int, 2>>);

    // ── 1. maxloc / minloc (strided arr, non-1 lb, MASK, BACK, DIM, multi-rep) ──
    {
        // Strided arr: logical [3, 9, 4, 9] (gaps hold 999 / -999)
        int raw[] = {3, 999, 9, -999, 4, 999, 9};
        arr<int, 1> v(raw, std::array<int, 1>{4}, std::array<int, 1>{1}, 2);
        auto r1 = maxloc(v);
        auto r2 = maxloc(v, true, true);
        auto r3 = minloc(v);
        CHECK_EQ(r1(1), 2);
        CHECK_EQ(r2(1), 4);
        CHECK_EQ(r3(1), 1);

        // Non-1 lower bound still reports 1-based position per Fortran MAXLOC/MINLOC
        int lb_raw[] = {10, 50, 20, 50};
        arr<int, 1> vl(lb_raw, std::array<int, 1>{4}, std::array<int, 1>{5}, 1);
        auto rl1 = maxloc(vl);
        auto rl2 = maxloc(vl, true, true);
        auto rl3 = minloc(vl);
        CHECK_EQ(rl1(1), 2);
        CHECK_EQ(rl2(1), 4);
        CHECK_EQ(rl3(1), 1);

        // Strided mask
        f2c_l4 mraw[] = {f2c_l4(0), f2c_l4(F2C_LOGICAL_TRUE_4),
                         f2c_l4(0), f2c_l4(F2C_LOGICAL_TRUE_4),
                         f2c_l4(F2C_LOGICAL_TRUE_4), f2c_l4(0),
                         f2c_l4(0)};
        arr<f2c_l4, 1> m(mraw, std::array<int, 1>{4}, std::array<int, 1>{1}, 2);
        auto rm1 = maxloc(v, m);
        auto rm2 = minloc(v, m);
        auto rm3 = maxloc(v, false);
        CHECK_EQ(rm1(1), 3);
        CHECK_EQ(rm2(1), 3);
        CHECK_EQ(rm3(1), 0);

        // 2D farrs (col-major: [ [1, 5], [7, 2], [7, 5] ])
        farrs<int, 2, 3, 1, 1> fa;
        fa.data()[0] = 1; fa.data()[1] = 5;
        fa.data()[2] = 7; fa.data()[3] = 2;
        fa.data()[4] = 7; fa.data()[5] = 5;
        auto ml = maxloc(fa);
        CHECK_EQ(ml(1), 1);
        CHECK_EQ(ml(2), 2);
        auto mlb = maxloc(fa, true, true);
        CHECK_EQ(mlb(1), 1);
        CHECK_EQ(mlb(2), 3);
        auto mld1 = maxloc(fa, 1);
        CHECK_EQ(mld1(1), 2);
        CHECK_EQ(mld1(2), 1);
        CHECK_EQ(mld1(3), 1);
        auto mld2 = maxloc(fa, 2);
        CHECK_EQ(mld2(1), 2);
        CHECK_EQ(mld2(2), 1);
        auto mld2b = maxloc(fa, 2, true, true);
        CHECK_EQ(mld2b(1), 3);
        CHECK_EQ(mld2b(2), 3);

        // fortran_array 2D
        int felems[] = {1, 5, 7, 2, 7, 5};
        std::ptrdiff_t fext[] = {2, 3}, flb[] = {10, 20};
        auto desc = fortran_array<int, 2>::from_contiguous(felems, fext, flb);
        auto dml = maxloc(desc);
        auto dmin1 = minloc(desc, 1);
        CHECK_EQ(dml(1), 1);
        CHECK_EQ(dml(2), 2);
        CHECK_EQ(dmin1(2), 2);

        // slice_view, part_ref_view, arrs_section, _ew_*, implied_do
        auto sl = desc.slice(all_bound{}, 21);
        auto slml = maxloc(sl);
        CHECK_EQ(slml(1), 1);

        arr<ValItem, 1> items(3);
        items(1) = ValItem{4, 99};
        items(2) = ValItem{8, 99};
        items(3) = ValItem{2, 99};
        part_ref_view prv(items, [](ValItem& e) -> int& { return (e.val); });
        auto pml = maxloc(prv);
        auto pmn = minloc(prv);
        CHECK_EQ(pml(1), 2);
        CHECK_EQ(pmn(1), 3);

        int off[] = {0, 0}, step[] = {1, 2}, cnt[] = {2, 3}, ext[] = {2, 3};
        arrs_section<int, 2> sec(fa.data(), off, step, cnt, ext);
        auto sml = maxloc(sec);
        CHECK_EQ(sml(1), 1);
        CHECK_EQ(sml(2), 2);

        auto ew = v + 1;
        auto eml = maxloc(ew);
        CHECK_EQ(eml(1), 2);
        auto gen = ido(1, 4, 1, [](int i) { return i == 3 ? 42 : i; });
        auto gml = maxloc(gen);
        auto gmn = minloc(gen);
        CHECK_EQ(gml(1), 3);
        CHECK_EQ(gmn(1), 1);
    }

    // ── 2. findloc (strided arr, MASK, BACK, DIM, multi-rep) ──
    {
        int raw[] = {5, 99, 2, 99, 5, 99, 8};
        arr<int, 1> v(raw, std::array<int, 1>{4}, std::array<int, 1>{1}, 2);
        auto f1 = findloc(v, 5);
        auto f2 = findloc(v, 5, true, true);
        auto f3 = findloc(v, 99);
        CHECK_EQ(f1(1), 1);
        CHECK_EQ(f2(1), 3);
        CHECK_EQ(f3(1), 0);

        f2c_l4 mraw[] = {f2c_l4(0), f2c_l4(F2C_LOGICAL_TRUE_4),
                         f2c_l4(F2C_LOGICAL_TRUE_4), f2c_l4(F2C_LOGICAL_TRUE_4)};
        arr<f2c_l4, 1> m(mraw, std::array<int, 1>{4}, std::array<int, 1>{1}, 1);
        auto fm1 = findloc(v, 5, m);
        auto fm2 = findloc(v, 5, false);
        CHECK_EQ(fm1(1), 3);
        CHECK_EQ(fm2(1), 0);

        farrs<int, 2, 2, 1, 1> fa;
        fa.data()[0] = 3; fa.data()[1] = 7;
        fa.data()[2] = 7; fa.data()[3] = 3;
        auto fl = findloc(fa, 7);
        CHECK_EQ(fl(1), 2);
        CHECK_EQ(fl(2), 1);
        auto flb = findloc(fa, 7, true, true);
        CHECK_EQ(flb(1), 1);
        CHECK_EQ(flb(2), 2);
        auto fld1 = findloc(fa, 7, 1);
        CHECK_EQ(fld1(1), 2);
        CHECK_EQ(fld1(2), 1);
        auto fld2 = findloc(fa, 7, 2);
        CHECK_EQ(fld2(1), 2);
        CHECK_EQ(fld2(2), 1);

        int felems[] = {3, 7, 7, 3};
        std::ptrdiff_t fext[] = {2, 2}, flb2[] = {1, 1};
        auto desc = fortran_array<int, 2>::from_contiguous(felems, fext, flb2);
        auto dfl1 = findloc(desc, 3, 1);
        CHECK_EQ(dfl1(1), 1);
        CHECK_EQ(dfl1(2), 2);

        arr<ValItem, 1> items(3);
        items(1) = ValItem{10, 0};
        items(2) = ValItem{20, 0};
        items(3) = ValItem{10, 0};
        part_ref_view prv(items, [](ValItem& e) -> int& { return (e.val); });
        auto pfl1 = findloc(prv, 10);
        auto pfl2 = findloc(prv, 10, true, true);
        CHECK_EQ(pfl1(1), 1);
        CHECK_EQ(pfl2(1), 3);

        auto gen = ido(1, 3, 1, [](int i) { return i * 10; });
        auto gfl = findloc(gen, 20);
        CHECK_EQ(gfl(1), 2);
    }

    // ── 3. pack / unpack (strided, scalar/array mask, short vector guard, char fill) ──
    {
        int raw[] = {10, -1, 20, -2, 30, -3, 40};
        arr<int, 1> v(raw, std::array<int, 1>{4}, std::array<int, 1>{1}, 2);
        f2c_l4 mraw[] = {f2c_l4(F2C_LOGICAL_TRUE_4), f2c_l4(99),
                         f2c_l4(0), f2c_l4(99),
                         f2c_l4(F2C_LOGICAL_TRUE_4), f2c_l4(99),
                         f2c_l4(0)};
        arr<f2c_l4, 1> m(mraw, std::array<int, 1>{4}, std::array<int, 1>{1}, 2);
        auto p1 = pack(v, m);
        CHECK_EQ(p1.size(), 2);
        CHECK_EQ(p1(1), 10);
        CHECK_EQ(p1(2), 30);

        auto p2 = pack(v, true);
        CHECK_EQ(p2.size(), 4);
        CHECK_EQ(p2(3), 30);

        arr<int, 1> pad(3);
        pad(1) = 7; pad(2) = 8; pad(3) = 9;
        auto p3 = pack(v, m, pad);
        CHECK_EQ(p3.size(), 3);
        CHECK_EQ(p3(1), 10);
        CHECK_EQ(p3(2), 30);
        CHECK_EQ(p3(3), 9);

        auto p4 = pack(v, false, pad);
        CHECK_EQ(p4.size(), 3);
        CHECK_EQ(p4(1), 7);

        // implied_do and part_ref_view pack
        arr<ValItem, 1> items(3);
        items(1) = ValItem{1, 0};
        items(2) = ValItem{5, 0};
        items(3) = ValItem{9, 0};
        part_ref_view prv(items, [](ValItem& e) -> int& { return (e.val); });
        arr<f2c_l4, 1> m3(3);
        m3(1) = f2c_l4(F2C_LOGICAL_TRUE_4); m3(2) = f2c_l4(0); m3(3) = f2c_l4(F2C_LOGICAL_TRUE_4);
        auto pp = pack(prv, m3);
        CHECK_EQ(pp.size(), 2);
        CHECK_EQ(pp(1), 1);
        CHECK_EQ(pp(2), 9);

        auto gen = ido(1, 3, 1, [](int i) { return i * 2; });
        auto pg = pack(gen, m3);
        CHECK_EQ(pg.size(), 2);
        CHECK_EQ(pg(1), 2);
        CHECK_EQ(pg(2), 6);

        // unpack: array field, scalar fill, short-vector j < nvec guard
        arr<int, 1> field(4);
        field(1) = 100; field(2) = 200; field(3) = 300; field(4) = 400;
        arr<int, 1> uvec(2);
        uvec(1) = 11; uvec(2) = 33;
        auto u1 = unpack(uvec, m, field);
        CHECK_EQ(u1.size(), 4);
        CHECK_EQ(u1(1), 11);
        CHECK_EQ(u1(2), 200);
        CHECK_EQ(u1(3), 33);
        CHECK_EQ(u1(4), 400);

        auto u2 = unpack(uvec, m, -1);
        CHECK_EQ(u2(1), 11);
        CHECK_EQ(u2(2), -1);
        CHECK_EQ(u2(3), 33);
        CHECK_EQ(u2(4), -1);

        // Short vector (1 element for 2 true mask positions): second stays field/fill
        arr<int, 1> short_vec(1);
        short_vec(1) = 77;
        auto u3 = unpack(short_vec, m, field);
        CHECK_EQ(u3(1), 77);
        CHECK_EQ(u3(3), 300);

        // Char scalar fill
        arr<fstring<2>, 1> cvec(2);
        cvec(1) = "ab"; cvec(2) = "cd";
        auto uc = unpack(cvec, m, "--");
        CHECK_EQ(uc.size(), 4);
        CHECK(uc(1) == "ab");
        CHECK(uc(2) == "--");
        CHECK(uc(3) == "cd");
        CHECK(uc(4) == "--");
    }

    // ── 4. vector_subscript (strided a & idx, non-1 lb, i4/i8, multi-rep) ──
    {
        int araw[] = {10, 999, 20, 999, 30, 999, 40};
        arr<int, 1> a(araw, std::array<int, 1>{4}, std::array<int, 1>{1}, 2);
        int iraw[] = {4, -1, 1, -1, 2};
        arr<f2c_i4, 1> i4(iraw, std::array<int, 1>{3}, std::array<int, 1>{1}, 2);
        auto r1 = vector_subscript(a, i4);
        CHECK_EQ(r1.size(), 3);
        CHECK_EQ(r1(1), 40);
        CHECK_EQ(r1(2), 10);
        CHECK_EQ(r1(3), 20);

        arr<f2c_i8, 1> i8(2);
        i8(1) = 3; i8(2) = 2;
        auto r2 = vector_subscript(a, i8);
        CHECK_EQ(r2.size(), 2);
        CHECK_EQ(r2(1), 30);
        CHECK_EQ(r2(2), 20);

        // Non-1 lower bound base
        int lraw[] = {100, 200, 300};
        arr<int, 1> alb(lraw, std::array<int, 1>{3}, std::array<int, 1>{5}, 1);
        arr<int, 1> idx_lb(2);
        idx_lb(1) = 7; idx_lb(2) = 5;
        auto rlb = vector_subscript(alb, idx_lb);
        CHECK_EQ(rlb(1), 300);
        CHECK_EQ(rlb(2), 100);

        // farrs, fortran_array, part_ref_view, implied_do, _ew_*
        farrs<int, 3, 1> fa;
        fa(1) = 11; fa(2) = 22; fa(3) = 33;
        auto rfa = vector_subscript(fa, i8);
        CHECK_EQ(rfa(1), 33);
        CHECK_EQ(rfa(2), 22);

        int felems[] = {5, 15, 25, 35};
        std::ptrdiff_t fext[] = {4}, flb[] = {2};
        auto desc = fortran_array<int, 1>::from_contiguous(felems, fext, flb);
        auto rdesc = vector_subscript(desc, i8);  // indices 3, 2 -> positions 1, 0 -> 15, 5
        CHECK_EQ(rdesc(1), 15);
        CHECK_EQ(rdesc(2), 5);

        arr<ValItem, 1> items(3);
        items(1) = ValItem{7, 0};
        items(2) = ValItem{8, 0};
        items(3) = ValItem{9, 0};
        part_ref_view prv(items, [](ValItem& e) -> int& { return (e.val); });
        auto rprv = vector_subscript(prv, i8);
        CHECK_EQ(rprv(1), 9);
        CHECK_EQ(rprv(2), 8);

        auto gen = ido(1, 3, 1, [](int i) { return i + 1; });
        auto rgen = vector_subscript(a, gen);  // indices 2, 3, 4 -> 20, 30, 40
        CHECK_EQ(rgen(1), 20);
        CHECK_EQ(rgen(2), 30);
        CHECK_EQ(rgen(3), 40);

        auto rew = vector_subscript(a + 1, i8);
        CHECK_EQ(rew(1), 31);
        CHECK_EQ(rew(2), 21);
    }

    // ── 5. is_contiguous / size_of / c_sizeof / storage_size ──
    {
        int raw[] = {1, 2, 3, 4, 5, 6};
        arr<int, 1> dense(raw, std::array<int, 1>{3}, std::array<int, 1>{1}, 1);
        arr<int, 1> strided(raw, std::array<int, 1>{3}, std::array<int, 1>{1}, 2);
        CHECK(is_contiguous(dense));
        CHECK(!is_contiguous(strided));
        CHECK_EQ(size_of(dense), 3 * sizeof(int));
        CHECK_EQ(c_sizeof(dense), 3 * sizeof(int));
        CHECK_EQ(storage_size(dense), static_cast<f2c_i8>(sizeof(int) * 8));

        farrs<double, 2, 2, 1, 1> fa;
        CHECK(is_contiguous(fa));
        CHECK_EQ(size_of(fa), 4 * sizeof(double));
        CHECK_EQ(storage_size(fa), static_cast<f2c_i8>(sizeof(double) * 8));

        double felems[] = {1.0, 2.0, 3.0, 4.0};
        std::ptrdiff_t fext[] = {2, 2}, flb[] = {1, 1};
        auto desc = fortran_array<double, 2>::from_contiguous(felems, fext, flb);
        CHECK(is_contiguous(desc));
        CHECK_EQ(size_of(desc), 4 * sizeof(double));
        CHECK_EQ(storage_size(desc), static_cast<f2c_i8>(sizeof(double) * 8));

        CHECK(is_contiguous(dense + 1));
        int off[] = {0}, step[] = {2}, cnt[] = {3}, ext[] = {6};
        arrs_section<int, 1> sec(raw, off, step, cnt, ext);
        auto ew = sec + 1;
        CHECK(!is_contiguous(ew));
        CHECK_EQ(size_of(ew), 3 * sizeof(int));
    }

    return rt_check::done();
}
