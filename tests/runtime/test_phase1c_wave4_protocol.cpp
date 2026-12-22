#include "runtime/common.h"
#include "check.h"
#include <array>
#include <cmath>
#include <limits>
#include <type_traits>
#include <vector>

using namespace f2c;

template<typename Void, template<typename...> class Op, typename... Args>
struct _detect : std::false_type {};
template<template<typename...> class Op, typename... Args>
struct _detect<std::void_t<Op<Args...>>, Op, Args...> : std::true_type {};
template<template<typename...> class Op, typename... Args>
inline constexpr bool _is_detected_v = _detect<void, Op, Args...>::value;

struct _add_op {
    int operator()(int a, int b) const { return a + b; }
};

template<typename A>
using _call_reduce_dim_t = decltype(f2c::reduce(std::declval<const A&>(), _add_op{}, 1));
template<typename A>
using _call_reduce_dim_m_t = decltype(f2c::reduce(std::declval<const A&>(), _add_op{}, 1, true));

struct ValItem {
    int val;
    int pad;
};

static bool near(double a, double b, double tol = 1e-12) {
    return std::fabs(a - b) <= tol;
}

int main() {
    // ── Negative SFINAE & dynamic_rank guards ──
    static_assert(!_is_detected_v<_call_reduce_dim_t, arrs_section<int, 2>>);
    static_assert(!_is_detected_v<_call_reduce_dim_t, ptr_array<int>>);
    static_assert(!_is_detected_v<_call_reduce_dim_t, fortran_array<int, 0>>);
    static_assert(!_is_detected_v<_call_reduce_dim_m_t, arrs_section<int, 2>>);
    static_assert(!_is_detected_v<_call_reduce_dim_m_t, ptr_array<int>>);

    // ── 1. reduce (strided arr, farrs, fortran_array, part_ref_view, implied_do, DIM, MASK, IDENTITY) ──
    {
        int raw[] = {3, 999, 4, 999, 5};
        arr<int, 1> v(raw, std::array<int, 1>{3}, std::array<int, 1>{1}, 2);
        CHECK_EQ(reduce(v, _add_op{}), 12);
        CHECK_EQ(reduce(v, _add_op{}, 1), 12);
        CHECK_EQ(reduce(v, _add_op{}, false, 77), 77);

        f2c_l4 mraw[] = {f2c_l4(F2C_LOGICAL_TRUE_4), f2c_l4(0),
                         f2c_l4(0), f2c_l4(0),
                         f2c_l4(F2C_LOGICAL_TRUE_4)};
        arr<f2c_l4, 1> m(mraw, std::array<int, 1>{3}, std::array<int, 1>{1}, 2);
        CHECK_EQ(reduce(v, _add_op{}, m), 8);
        CHECK_EQ(reduce(v, _add_op{}, m, 0), 8);

        farrs<int, 2, 3, 1, 1> fa;
        fa.data()[0] = 1; fa.data()[1] = 2;
        fa.data()[2] = 3; fa.data()[3] = 4;
        fa.data()[4] = 5; fa.data()[5] = 6;
        auto rd1 = reduce(fa, _add_op{}, 1);
        CHECK_EQ(rd1(1), 3);
        CHECK_EQ(rd1(2), 7);
        CHECK_EQ(rd1(3), 11);
        auto rd2 = reduce(fa, _add_op{}, 2);
        CHECK_EQ(rd2(1), 9);
        CHECK_EQ(rd2(2), 12);
        auto rd1f = reduce(fa, _add_op{}, 1, false, -5);
        CHECK_EQ(rd1f(1), -5);
        CHECK_EQ(rd1f(3), -5);

        int felems[] = {1, 2, 3, 4};
        std::ptrdiff_t fext[] = {2, 2}, flb[] = {1, 1};
        auto desc = fortran_array<int, 2>::from_contiguous(felems, fext, flb);
        CHECK_EQ(reduce(desc, _add_op{}), 10);
        auto drd = reduce(desc, _add_op{}, 1);
        CHECK_EQ(drd(1), 3);
        CHECK_EQ(drd(2), 7);

        arr<ValItem, 1> items(3);
        items(1) = ValItem{2, 100};
        items(2) = ValItem{3, 100};
        items(3) = ValItem{7, 100};
        part_ref_view prv(items, [](ValItem& e) -> int& { return (e.val); });
        CHECK_EQ(reduce(prv, _add_op{}), 12);

        auto gen = ido(1, 4, 1, [](int i) { return i * 2; });
        CHECK_EQ(reduce(gen, _add_op{}), 20);
    }

    // ── 2. size (array, strided, multi-rep, scalar fallback) ──
    {
        int raw[] = {1, 9, 2, 9, 3, 9, 4};
        arr<int, 1> v(raw, std::array<int, 1>{4}, std::array<int, 1>{1}, 2);
        CHECK_EQ(size(v), 4);
        CHECK_EQ(size(v, 1), 4);
        CHECK_EQ(size(42), 1);
        CHECK_EQ(size(42, 1), 1);
        CHECK_EQ(size(42, 2), 0);

        farrs<int, 2, 3, 1, 1> fa;
        CHECK_EQ(size(fa), 6);
        CHECK_EQ(size(fa, 1), 2);
        CHECK_EQ(size(fa, 2), 3);

        int felems[] = {1, 2, 3, 4, 5, 6};
        std::ptrdiff_t fext[] = {2, 3}, flb[] = {1, 1};
        auto desc = fortran_array<int, 2>::from_contiguous(felems, fext, flb);
        CHECK_EQ(size(desc), 6);
        CHECK_EQ(size(desc, 2), 3);
        auto sl = desc.slice(all_bound{}, 2);
        CHECK_EQ(size(sl), 2);

        arr<ValItem, 1> items(3);
        items(1) = ValItem{1, 0}; items(2) = ValItem{2, 0}; items(3) = ValItem{3, 0};
        part_ref_view prv(items, [](ValItem& e) -> int& { return (e.val); });
        CHECK_EQ(size(prv), 3);

        auto ew = v + 10;
        CHECK_EQ(size(ew), 4);
    }

    // ── 3. cshift / eoshift (strided, scalar/array shift, array/scalar boundary, descriptor) ──
    {
        int raw[] = {10, 99, 20, 99, 30, 99, 40};
        arr<int, 1> v(raw, std::array<int, 1>{4}, std::array<int, 1>{1}, 2);
        auto cs = cshift(v, 1);
        CHECK_EQ(cs(1), 20);
        CHECK_EQ(cs(2), 30);
        CHECK_EQ(cs(3), 40);
        CHECK_EQ(cs(4), 10);

        auto es = eoshift(v, 1, eoshift_boundary(-1));
        CHECK_EQ(es(1), 20);
        CHECK_EQ(es(2), 30);
        CHECK_EQ(es(3), 40);
        CHECK_EQ(es(4), -1);

        auto es2 = eoshift(v, 1, 1, -1);
        CHECK_EQ(es2(1), 20);
        CHECK_EQ(es2(4), -1);

        int felems[] = {1, 2, 3, 4, 5, 6};
        std::ptrdiff_t fext[] = {2, 3}, flb[] = {1, 1};
        auto desc = fortran_array<int, 2>::from_contiguous(felems, fext, flb);
        arr<f2c_i4, 1> sh(3);
        sh(1) = 1; sh(2) = -1; sh(3) = 0;
        auto cds = cshift(desc, sh);
        CHECK_EQ(cds(1, 1), 2);
        CHECK_EQ(cds(2, 1), 1);
        CHECK_EQ(cds(1, 2), 4);
        CHECK_EQ(cds(2, 2), 3);
        CHECK_EQ(cds(1, 3), 5);

        arr<int, 1> bd(3);
        bd(1) = 77; bd(2) = 88; bd(3) = 99;
        auto eds = eoshift(desc, sh, bd);
        CHECK_EQ(eds(1, 1), 2);
        CHECK_EQ(eds(2, 1), 77);
        CHECK_EQ(eds(1, 2), 88);
        CHECK_EQ(eds(2, 2), 3);
        CHECK_EQ(eds(1, 3), 5);
        CHECK_EQ(eds(2, 3), 6);

        farrs<int, 2, 2, 1, 1> fa;
        fa.data()[0] = 10; fa.data()[1] = 20; fa.data()[2] = 30; fa.data()[3] = 40;
        arr<f2c_i4, 1> sh2(2); sh2(1) = 1; sh2(2) = 0;
        auto cfa = cshift(fa, sh2, 2);
        CHECK_EQ(cfa(1, 1), 30);
        CHECK_EQ(cfa(1, 2), 10);
        CHECK_EQ(cfa(2, 1), 20);
        CHECK_EQ(cfa(2, 2), 40);
    }

    // ── 4. reshape (strided source, shape, pad, order, multi-rep) ──
    {
        int sraw[] = {1, -1, 2, -1, 3, -1, 4, -1, 5};
        arr<int, 1> src(sraw, std::array<int, 1>{5}, std::array<int, 1>{1}, 2);
        int praw[] = {90, -1, 91};
        arr<int, 1> pad(praw, std::array<int, 1>{2}, std::array<int, 1>{1}, 2);
        int shraw[] = {2, -1, 4};
        arr<int, 1> sh(shraw, std::array<int, 1>{2}, std::array<int, 1>{1}, 2);
        int oraw[] = {2, -1, 1};
        arr<int, 1> ord(oraw, std::array<int, 1>{2}, std::array<int, 1>{1}, 2);

        auto r1 = reshape<2>(src, sh, pad, ord);
        CHECK_EQ(r1.extent(0), 2);
        CHECK_EQ(r1.extent(1), 4);
        CHECK_EQ(r1(1, 1), 1);
        CHECK_EQ(r1(1, 2), 2);
        CHECK_EQ(r1(1, 3), 3);
        CHECK_EQ(r1(1, 4), 4);
        CHECK_EQ(r1(2, 1), 5);
        CHECK_EQ(r1(2, 2), 90);
        CHECK_EQ(r1(2, 3), 91);
        CHECK_EQ(r1(2, 4), 90);

        auto gen = ido(1, 4, 1, [](int i) { return i; });
        auto r2 = reshape<2>(gen, {2, 2});
        CHECK_EQ(r2(1, 1), 1);
        CHECK_EQ(r2(2, 1), 2);
        CHECK_EQ(r2(1, 2), 3);
        CHECK_EQ(r2(2, 2), 4);

        auto r3 = reshape<2>(src, sh);
        CHECK_EQ(r3(1, 1), 1);
        CHECK_EQ(r3(2, 1), 2);
        CHECK_EQ(r3(1, 3), 5);
        CHECK_EQ(r3(2, 3), 0);
    }

    // ── 5. lbound / ubound / huge ──
    {
        int raw[] = {1, 2, 3, 4};
        arr<int, 1> a(raw, std::array<int, 1>{4}, std::array<int, 1>{5}, 1);
        CHECK_EQ(lbound(a, 1), 5);
        CHECK_EQ(ubound(a, 1), 8);
        CHECK_EQ(lbound(42, 1), 1);
        CHECK_EQ(ubound(42, 1), 0);
        CHECK_EQ(lbound(42, 2), 0);
        CHECK_EQ(ubound(42, 2), 0);

        CHECK_EQ(huge(a), std::numeric_limits<int>::max());
        CHECK_EQ(huge(0), std::numeric_limits<int>::max());

        farrs<double, 2, 2, 1, 1> fa;
        CHECK(huge(fa) == std::numeric_limits<double>::max());

        double felems[] = {1.0, 2.0};
        std::ptrdiff_t fext[] = {2}, flb[] = {-3};
        auto desc = fortran_array<double, 1>::from_contiguous(felems, fext, flb);
        CHECK_EQ(lbound(desc, 1), -3);
        CHECK_EQ(ubound(desc, 1), -2);
        CHECK(huge(desc) == std::numeric_limits<double>::max());
    }

    // ── 6. Strided arr binary, mixed, unary, and complex scalar ops ──
    {
        int iraw[] = {2, 999, 4, 999, 6};
        arr<int, 1> vi(iraw, std::array<int, 1>{3}, std::array<int, 1>{1}, 2);
        double draw[] = {1.5, -999.0, 2.5, -999.0, 3.5};
        arr<double, 1> vd(draw, std::array<int, 1>{3}, std::array<int, 1>{1}, 2);

        auto sum_ii = _arr_ew_add(vi, vi);
        CHECK_EQ(sum_ii(1), 4);
        CHECK_EQ(sum_ii(2), 8);
        CHECK_EQ(sum_ii(3), 12);

        auto mul_id = _arr_ew_mul(vi, vd);
        CHECK(near(mul_id(1), 3.0));
        CHECK(near(mul_id(2), 10.0));
        CHECK(near(mul_id(3), 21.0));

        auto neg_i = -vi;
        CHECK_EQ(neg_i(1), -2);
        CHECK_EQ(neg_i(2), -4);
        CHECK_EQ(neg_i(3), -6);

        f2c_l4 lraw[] = {f2c_l4(F2C_LOGICAL_TRUE_4), f2c_l4(0),
                         f2c_l4(0), f2c_l4(F2C_LOGICAL_TRUE_4),
                         f2c_l4(F2C_LOGICAL_TRUE_4)};
        arr<f2c_l4, 1> vl(lraw, std::array<int, 1>{3}, std::array<int, 1>{1}, 2);
        auto nl = !vl;
        CHECK(!static_cast<bool>(nl(1)));
        CHECK(static_cast<bool>(nl(2)));
        CHECK(!static_cast<bool>(nl(3)));

        f2c_c16 z{1.0, 2.0};
        auto z1 = z * vd;
        CHECK(near(z1(1).r, 1.5) && near(z1(1).i, 3.0));
        CHECK(near(z1(3).r, 3.5) && near(z1(3).i, 7.0));
        auto z2 = vd + z;
        CHECK(near(z2(2).r, 3.5) && near(z2(2).i, 2.0));
        auto z3 = z - vd;
        CHECK(near(z3(2).r, -1.5) && near(z3(2).i, 2.0));
    }

    // ── 7. write.h _array_fmt_text on fstring array ──
    {
        arr<fstring<3>, 1> fmt(2);
        fmt(1) = "(I3";
        fmt(2) = ")  ";
        std::string text = _array_fmt_text(fmt);
        CHECK_EQ(text, std::string("(I3)"));
    }

    return rt_check::done();
}
