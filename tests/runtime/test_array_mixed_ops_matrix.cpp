// W2-M3 / W5-B Array Mixed Ops & Fortran Promotion Orthogonal Matrix
// (deterministic 4-class manifest).
//
// Manifest (4 classes per R2/R5/E3):
//   Class 1 — Supported:
//     Containers: arr<T,N>, section_view_1d<T,PR,C>, fortran_array<T,R>,
//                 fortran_array<T,R>::slice_view<K>, part_ref_view<Base,Acc>,
//                 ptr_array<T,R>, farrs, arrs_section, lazy _ew_* trees.
//     Types:      f2c_i1, f2c_i2, f2c_i4, f2c_i8, f2c_r4, f2c_r8, f2c_c8, f2c_c16,
//                 f2c_l1, f2c_l4, f2c_l8, fstring<N>.
//     Ops:        Binary arithmetic (+, -, *, /) array-array & array-scalar & scalar-array;
//                 Unary -; Relational (==, !=, <, <=, >, >=) with Fortran promotion;
//                 Logical (&&, ||, !) array-array & array-scalar & scalar-array.
//     E3 rule:    1_1 + 1_2 asserts BOTH value == 2 AND result element kind == 2
//                 (sizeof == 2, std::is_same_v<elem, f2c_i2>), across all containers.
//   Class 2 — Gap:
//     None open (E3 int8+int16 widening to int, c8*r8 truncation to c8 in _ew_apply,
//     and mixed array-scalar comparison static_cast<T>(s) truncation fixed on this branch).
//   Class 3 — Invalid (negative SFINAE checks):
//     has_fortran_common_type_v<fstring<4>, int> == false;
//     has_fortran_common_type_v<f2c_l4, int> == false.
//   Class 4 — N/A (excluded by Fortran 2018 standard, verified SFINAE-rejected):
//     - COMPLEX ordering (<, <=, >, >=) across arr, fortran_array, slice_view,
//       section_view_1d, part_ref_view, ptr_array, and lazy _ew_* trees.
//     - LOGICAL arithmetic (+, -, *, /).

#include <cmath>
#include <cstdint>
#include <type_traits>

#include "check.h"
#include "runtime/common.h"

using namespace f2c;

namespace {

template<typename A, typename B, typename = void>
struct can_lt : std::false_type {};
template<typename A, typename B>
struct can_lt<A, B, std::void_t<decltype(std::declval<const A&>() < std::declval<const B&>())>>
    : std::true_type {};

template<typename A, typename B, typename = void>
struct can_le : std::false_type {};
template<typename A, typename B>
struct can_le<A, B, std::void_t<decltype(std::declval<const A&>() <= std::declval<const B&>())>>
    : std::true_type {};

template<typename A, typename B, typename = void>
struct can_gt : std::false_type {};
template<typename A, typename B>
struct can_gt<A, B, std::void_t<decltype(std::declval<const A&>() > std::declval<const B&>())>>
    : std::true_type {};

template<typename A, typename B, typename = void>
struct can_ge : std::false_type {};
template<typename A, typename B>
struct can_ge<A, B, std::void_t<decltype(std::declval<const A&>() >= std::declval<const B&>())>>
    : std::true_type {};

template<typename A, typename B, typename = void>
struct can_eq : std::false_type {};
template<typename A, typename B>
struct can_eq<A, B, std::void_t<decltype(std::declval<const A&>() == std::declval<const B&>())>>
    : std::true_type {};

bool near(double a, double b, double tol = 1e-12) {
    return std::fabs(a - b) <= tol;
}

struct RecI1 { f2c_i1 v; f2c_l4 flag; f2c_c8 z; };
struct RecI2 { f2c_i2 v; f2c_l8 flag; };

} // namespace

int main() {
    // ── 1. Exhaustive compile-time verification of f2c::fortran_common_type_t (F2018 Table 10.2) ──
    // Integer x Integer (E3: NO C++ integral promotion to 4-byte int!)
    static_assert(std::is_same_v<fortran_common_type_t<f2c_i1, f2c_i1>, f2c_i1>);
    static_assert(sizeof(fortran_common_type_t<f2c_i1, f2c_i1>) == 1);
    static_assert(std::is_same_v<fortran_common_type_t<f2c_i1, f2c_i2>, f2c_i2>);
    static_assert(std::is_same_v<fortran_common_type_t<f2c_i2, f2c_i1>, f2c_i2>);
    static_assert(sizeof(fortran_common_type_t<f2c_i1, f2c_i2>) == 2);
    static_assert(std::is_same_v<fortran_common_type_t<f2c_i1, f2c_i4>, f2c_i4>);
    static_assert(std::is_same_v<fortran_common_type_t<f2c_i1, f2c_i8>, f2c_i8>);
    static_assert(std::is_same_v<fortran_common_type_t<f2c_i2, f2c_i2>, f2c_i2>);
    static_assert(std::is_same_v<fortran_common_type_t<f2c_i2, f2c_i4>, f2c_i4>);
    static_assert(std::is_same_v<fortran_common_type_t<f2c_i2, f2c_i8>, f2c_i8>);
    static_assert(std::is_same_v<fortran_common_type_t<f2c_i4, f2c_i8>, f2c_i8>);
    static_assert(std::is_same_v<fortran_common_type_t<f2c_i8, f2c_i4>, f2c_i8>);

    // Real x Integer (Fortran keeps EXACT real kind: r4 + i8 -> r4!)
    static_assert(std::is_same_v<fortran_common_type_t<f2c_r4, f2c_i1>, f2c_r4>);
    static_assert(std::is_same_v<fortran_common_type_t<f2c_r4, f2c_i2>, f2c_r4>);
    static_assert(std::is_same_v<fortran_common_type_t<f2c_r4, f2c_i4>, f2c_r4>);
    static_assert(std::is_same_v<fortran_common_type_t<f2c_r4, f2c_i8>, f2c_r4>);
    static_assert(std::is_same_v<fortran_common_type_t<f2c_i8, f2c_r4>, f2c_r4>);
    static_assert(std::is_same_v<fortran_common_type_t<f2c_r8, f2c_i1>, f2c_r8>);
    static_assert(std::is_same_v<fortran_common_type_t<f2c_r8, f2c_i8>, f2c_r8>);
    static_assert(std::is_same_v<fortran_common_type_t<f2c_r4, f2c_r8>, f2c_r8>);
    static_assert(std::is_same_v<fortran_common_type_t<f2c_r8, f2c_r4>, f2c_r8>);

    // Complex x Integer / Real / Complex (c8 + r8 -> c16!)
    static_assert(std::is_same_v<fortran_common_type_t<f2c_c8, f2c_i1>, f2c_c8>);
    static_assert(std::is_same_v<fortran_common_type_t<f2c_c8, f2c_i8>, f2c_c8>);
    static_assert(std::is_same_v<fortran_common_type_t<f2c_c8, f2c_r4>, f2c_c8>);
    static_assert(std::is_same_v<fortran_common_type_t<f2c_c8, f2c_r8>, f2c_c16>);
    static_assert(std::is_same_v<fortran_common_type_t<f2c_r8, f2c_c8>, f2c_c16>);
    static_assert(std::is_same_v<fortran_common_type_t<f2c_c8, f2c_c16>, f2c_c16>);
    static_assert(std::is_same_v<fortran_common_type_t<f2c_c16, f2c_i1>, f2c_c16>);
    static_assert(std::is_same_v<fortran_common_type_t<f2c_c16, f2c_r4>, f2c_c16>);
    static_assert(std::is_same_v<fortran_common_type_t<f2c_c16, f2c_r8>, f2c_c16>);

    // Class 3: Non-numeric types rejected cleanly
    static_assert(!has_fortran_common_type_v<fstring<4>, int>);
    static_assert(!has_fortran_common_type_v<f2c_l4, int>);
    static_assert(!has_fortran_common_type_v<f2c_l4, f2c_l4>);

    // ── 2. Class 4 (N/A): COMPLEX ordering (<, <=, >, >=) SFINAE-rejected everywhere ──
    static_assert(can_eq<arr<f2c_c8, 1>, arr<f2c_c8, 1>>::value);
    static_assert(can_eq<arr<f2c_c8, 1>, f2c_r8>::value);
    static_assert(!can_lt<arr<f2c_c8, 1>, arr<f2c_c8, 1>>::value);
    static_assert(!can_le<arr<f2c_c8, 1>, arr<f2c_c16, 1>>::value);
    static_assert(!can_gt<arr<f2c_c8, 1>, double>::value);
    static_assert(!can_ge<double, arr<f2c_c16, 1>>::value);
    static_assert(!can_lt<fortran_array<f2c_c8, 2>, fortran_array<f2c_c8, 2>>::value);
    static_assert(!can_lt<fortran_array<f2c_c8, 2>::slice_view<2>, double>::value);
    static_assert(!can_lt<section_view_1d<f2c_c8, 2, true>, double>::value);
    static_assert(!can_lt<ptr_array<f2c_c8, 1>, double>::value);
    auto get_z = [](RecI1& r) -> f2c_c8& { return r.z; };
    using part_z_t = part_ref_view<arr<RecI1, 1>, decltype(get_z)>;
    static_assert(!can_lt<part_z_t, double>::value);
    static_assert(can_eq<part_z_t, f2c_c8>::value);
    // Lazy _ew_* complex tree also rejects ordering
    {
        arr<f2c_c8, 1> ca(2);
        auto lazy_c = ca + f2c_c8{1.0f, 0.0f};
        static_assert(!can_lt<decltype(lazy_c), f2c_c8>::value);
        static_assert(!can_lt<decltype(lazy_c), double>::value);
        static_assert(can_eq<decltype(lazy_c), f2c_c8>::value);
    }

    // ── 3. E3 (1_1 + 1_2 -> value 2 AND sizeof == 2 / kind == 2) across ALL 6 containers ──
    {
        // (a) arr<f2c_i1, 1> + arr<f2c_i2, 1> and + scalar f2c_i2
        arr<f2c_i1, 1> a1(3);
        arr<f2c_i2, 1> a2(3);
        a1(1) = 1; a1(2) = 2; a1(3) = 3;
        a2(1) = 1; a2(2) = 10; a2(3) = 100;

        auto e_arr = a1 + a2;
        static_assert(std::is_same_v<f2c_elem_t<decltype(e_arr)>, f2c_i2>);
        static_assert(sizeof(f2c_elem_t<decltype(e_arr)>) == 2);
        CHECK_EQ(e_arr(1), f2c_i2(2));
        CHECK_EQ(e_arr(3), f2c_i2(103));

        auto e_scl_r = a1 + f2c_i2(1);
        auto e_scl_l = f2c_i2(1) + a1;
        static_assert(std::is_same_v<f2c_elem_t<decltype(e_scl_r)>, f2c_i2>);
        static_assert(sizeof(f2c_elem_t<decltype(e_scl_r)>) == 2);
        static_assert(std::is_same_v<f2c_elem_t<decltype(e_scl_l)>, f2c_i2>);
        CHECK_EQ(e_scl_r(1), f2c_i2(2));
        CHECK_EQ(e_scl_l(1), f2c_i2(2));

        // Rvalue arr<f2c_i1, 1>&& + f2c_i2 (lazy _ew_own expression, zero extra copy)
        auto e_rval = arr<f2c_i1, 1>(a1) + f2c_i2(1);
        static_assert(_is_ew_expr<decltype(e_rval)>::value);
        static_assert(std::is_same_v<f2c_elem_t<decltype(e_rval)>, f2c_i2>);
        static_assert(f2c_result_rank_v<decltype(e_rval)> == 1);
        CHECK_EQ(e_rval(1), f2c_i2(2));

        // (b) section_view_1d (col_proxy & row_proxy)
        arr<f2c_i1, 2> m1(2, 2);
        arr<f2c_i2, 2> m2(2, 2);
        m1(1, 1) = 1; m1(2, 1) = 2; m1(1, 2) = 3; m1(2, 2) = 4;
        m2(1, 1) = 1; m2(2, 1) = 1; m2(1, 2) = 1; m2(2, 2) = 1;

        auto sv_sum = m1.col(1) + m2.row(1);
        static_assert(std::is_same_v<f2c_elem_t<decltype(sv_sum)>, f2c_i2>);
        static_assert(sizeof(f2c_elem_t<decltype(sv_sum)>) == 2);
        CHECK_EQ(sv_sum(1), f2c_i2(2));
        CHECK_EQ(sv_sum(2), f2c_i2(3));

        auto sv_scl = m1.row(1) + f2c_i2(1);
        static_assert(std::is_same_v<f2c_elem_t<decltype(sv_scl)>, f2c_i2>);
        CHECK_EQ(sv_scl(1), f2c_i2(2));
        CHECK_EQ(sv_scl(2), f2c_i2(4));

        // (c) fortran_array<f2c_i1, 2> & fortran_array::slice_view<1> & slice_view<2>
        f2c_i1 raw1[4] = {1, 2, 3, 4};
        f2c_i2 raw2[4] = {1, 1, 1, 1};
        std::ptrdiff_t ext2[2] = {2, 2}, lb2[2] = {1, 1};
        auto fa1 = fortran_array<f2c_i1, 2>::from_contiguous(raw1, ext2, lb2);
        auto fa2 = fortran_array<f2c_i2, 2>::from_contiguous(raw2, ext2, lb2);

        auto fa_sum = fa1 + fa2;
        static_assert(std::is_same_v<f2c_elem_t<decltype(fa_sum)>, f2c_i2>);
        CHECK_EQ(fa_sum.flat_elem(0), f2c_i2(2));
        CHECK_EQ(fa_sum.flat_elem(3), f2c_i2(5));

        auto sl2_1 = fa1.slice(range{1, 2, 1}, range{1, 2, 1});
        auto sl2_2 = fa2.slice(range{1, 2, 1}, range{1, 2, 1});
        auto sl2_sum = sl2_1 + sl2_2;
        static_assert(_is_ew_expr<decltype(sl2_sum)>::value);
        static_assert(std::is_same_v<f2c_elem_t<decltype(sl2_sum)>, f2c_i2>);
        static_assert(f2c_result_rank_v<decltype(sl2_sum)> == 2);
        CHECK_EQ(sl2_sum(1, 1), f2c_i2(2));
        CHECK_EQ(sl2_sum(2, 2), f2c_i2(5));

        auto sl2_scl = sl2_1 + f2c_i2(1);
        static_assert(_is_ew_expr<decltype(sl2_scl)>::value);
        static_assert(std::is_same_v<f2c_elem_t<decltype(sl2_scl)>, f2c_i2>);
        static_assert(f2c_result_rank_v<decltype(sl2_scl)> == 2);
        CHECK_EQ(sl2_scl(1, 1), f2c_i2(2));

        auto sl2_lsub = f2c_i2(10) - sl2_1;
        static_assert(_is_ew_expr<decltype(sl2_lsub)>::value);
        static_assert(std::is_same_v<f2c_elem_t<decltype(sl2_lsub)>, f2c_i2>);
        static_assert(f2c_result_rank_v<decltype(sl2_lsub)> == 2);
        CHECK_EQ(sl2_lsub(1, 1), f2c_i2(9));

        // Cross-container: slice_view<2> + arr<f2c_i2, 2> & arr<f2c_i2, 1>
        auto sl2_m2 = sl2_1 + m2;
        static_assert(_is_ew_expr<decltype(sl2_m2)>::value);
        static_assert(std::is_same_v<f2c_elem_t<decltype(sl2_m2)>, f2c_i2>);
        static_assert(f2c_result_rank_v<decltype(sl2_m2)> == 2);
        CHECK_EQ(sl2_m2(1, 1), f2c_i2(2));
        auto m2_sl2 = m2 - sl2_1;
        static_assert(_is_ew_expr<decltype(m2_sl2)>::value);
        static_assert(std::is_same_v<f2c_elem_t<decltype(m2_sl2)>, f2c_i2>);
        static_assert(f2c_result_rank_v<decltype(m2_sl2)> == 2);
        CHECK_EQ(m2_sl2(1, 1), f2c_i2(0));

        // (d) part_ref_view
        arr<RecI1, 1> recs1(2);
        recs1(1) = {1, f2c_l4(F2C_LOGICAL_TRUE_4), {1.0f, 2.0f}};
        recs1(2) = {2, f2c_l4(0), {3.0f, 0.0f}};
        arr<RecI2, 1> recs2(2);
        recs2(1) = {1, f2c_l8(F2C_LOGICAL_TRUE_8)};
        recs2(2) = {10, f2c_l8(F2C_LOGICAL_TRUE_8)};

        auto pv1 = part_ref(recs1, [](RecI1& r) -> f2c_i1& { return r.v; });
        auto pv2 = part_ref(recs2, [](RecI2& r) -> f2c_i2& { return r.v; });
        auto pv_sum = pv1 + pv2;
        static_assert(std::is_same_v<decltype(pv_sum), arr<f2c_i2, 1>>);
        CHECK_EQ(pv_sum(1), f2c_i2(2));
        CHECK_EQ(pv_sum(2), f2c_i2(12));

        auto pv_scl = pv1 + f2c_i2(1);
        static_assert(_is_ew_expr<decltype(pv_scl)>::value);
        static_assert(std::is_same_v<f2c_elem_t<decltype(pv_scl)>, f2c_i2>);
        static_assert(f2c_result_rank_v<decltype(pv_scl)> == 1);
        CHECK_EQ(pv_scl(1), f2c_i2(2));

        auto pv_neg = -pv1;
        static_assert(std::is_same_v<decltype(pv_neg), arr<f2c_i1, 1>>);
        CHECK_EQ(pv_neg(1), f2c_i1(-1));

        // (e) ptr_array
        ptr_array<f2c_i1, 1> p1;
        ptr_array<f2c_i2, 1> p2;
        p1.bind_to(a1);
        p2.bind_to(a2);
        auto p_sum = p1 + p2;
        static_assert(std::is_same_v<decltype(p_sum), arr<f2c_i2, 1>>);
        CHECK_EQ(p_sum(1), f2c_i2(2));
        CHECK_EQ(p_sum(3), f2c_i2(103));
        auto p_scl = f2c_i2(1) + p1;
        static_assert(_is_ew_expr<decltype(p_scl)>::value);
        static_assert(std::is_same_v<f2c_elem_t<decltype(p_scl)>, f2c_i2>);
        static_assert(f2c_result_rank_v<decltype(p_scl)> == 1);
        CHECK_EQ(p_scl(1), f2c_i2(2));
    }

    // ── 4. Mixed r4 + i8 -> r4 and c8 + r8 -> c16 (precision preservation!) ──
    {
        arr<f2c_r4, 1> rf(2); rf(1) = 1.5f; rf(2) = 2.5f;
        arr<f2c_i8, 1> i8(2); i8(1) = 10; i8(2) = 20;
        auto r_r4_i8 = rf + i8;
        static_assert(std::is_same_v<f2c_elem_t<decltype(r_r4_i8)>, f2c_r4>);
        CHECK(near(r_r4_i8(1), 11.5, 1e-6));
        CHECK(near(r_r4_i8(2), 22.5, 1e-6));

        auto r_r4_scl = rf + f2c_i8(4);
        static_assert(std::is_same_v<f2c_elem_t<decltype(r_r4_scl)>, f2c_r4>);
        CHECK(near(r_r4_scl(1), 5.5, 1e-6));

        // c8 + r8 -> c16 preserves full double precision beyond float's 24-bit mantissa!
        arr<f2c_c8, 1> vc8(2);
        vc8(1) = f2c_c8{1.0f, 2.0f};
        vc8(2) = f2c_c8{0.0f, -1.0f};
        const double tiny = 1.0e-12;
        auto vc_r8 = vc8 + tiny;
        static_assert(std::is_same_v<f2c_elem_t<decltype(vc_r8)>, f2c_c16>);
        CHECK(near(vc_r8(1).r, 1.0 + tiny, 1e-15));
        CHECK(near(vc_r8(1).i, 2.0, 1e-15));

        // Complex slice_view<2> * double scalar -> arr<f2c_c16, 2>
        f2c_c8 craw[4] = {{1.0f, 2.0f}, {3.0f, 4.0f}, {5.0f, 6.0f}, {7.0f, 8.0f}};
        std::ptrdiff_t ext2[2] = {2, 2}, lb2[2] = {1, 1};
        auto fac = fortran_array<f2c_c8, 2>::from_contiguous(craw, ext2, lb2);
        auto csl = fac.slice(range{1, 2, 1}, range{1, 2, 1});
        auto csl_r8 = csl + tiny;
        static_assert(_is_ew_expr<decltype(csl_r8)>::value);
        static_assert(std::is_same_v<f2c_elem_t<decltype(csl_r8)>, f2c_c16>);
        static_assert(f2c_result_rank_v<decltype(csl_r8)> == 2);
        CHECK(near(csl_r8(1, 1).r, 1.0 + tiny, 1e-15));
    }

    // ── 5. Comparisons across all containers with exact Fortran promotion (no 2.5 -> 2 truncation!) ──
    {
        arr<int, 1> iv(3);
        iv(1) = 1; iv(2) = 2; iv(3) = 3;
        auto m_lt = iv < 2.5;
        auto m_gt = 2.5 > iv;
        auto m_eq = iv == 2.5;
        auto m_ne = 2.5 != iv;
        CHECK(static_cast<bool>(m_lt(1)) && static_cast<bool>(m_lt(2)) && !static_cast<bool>(m_lt(3)));
        CHECK(static_cast<bool>(m_gt(1)) && static_cast<bool>(m_gt(2)) && !static_cast<bool>(m_gt(3)));
        CHECK(!static_cast<bool>(m_eq(1)) && !static_cast<bool>(m_eq(2)) && !static_cast<bool>(m_eq(3)));
        CHECK(static_cast<bool>(m_ne(1)) && static_cast<bool>(m_ne(2)) && static_cast<bool>(m_ne(3)));

        // Strided arr<int, 1> comparison with double scalar
        int sbuf[6] = {1, 99, 2, 99, 3, 99};
        arr<int, 1> sv(sbuf, {3}, {1}, 2);
        auto sm = sv < 2.5;
        CHECK(static_cast<bool>(sm(1)) && static_cast<bool>(sm(2)) && !static_cast<bool>(sm(3)));

        // Mixed array-array ordering: arr<int> < arr<double>
        arr<double, 1> dv(3);
        dv(1) = 1.5; dv(2) = 2.0; dv(3) = 2.5;
        auto mm = iv < dv;
        CHECK(static_cast<bool>(mm(1)) && !static_cast<bool>(mm(2)) && !static_cast<bool>(mm(3)));

        // fortran_array, slice_view<2>, section_view_1d, part_ref_view, ptr_array vs 2.5
        int raw4[4] = {1, 2, 3, 4};
        std::ptrdiff_t ext2[2] = {2, 2}, lb2[2] = {1, 1};
        auto fai = fortran_array<int, 2>::from_contiguous(raw4, ext2, lb2);
        auto sli = fai.slice(range{1, 2, 1}, range{1, 2, 1});
        auto c_fa = fai < 2.5;
        auto c_sl = sli < 2.5;
        CHECK(static_cast<bool>(c_fa(1, 1)) && static_cast<bool>(c_fa(2, 1))
              && !static_cast<bool>(c_fa(1, 2)) && !static_cast<bool>(c_fa(2, 2)));
        CHECK(static_cast<bool>(c_sl(1, 1)) && static_cast<bool>(c_sl(2, 1))
              && !static_cast<bool>(c_sl(1, 2)) && !static_cast<bool>(c_sl(2, 2)));

        arr<int, 2> mi(2, 2);
        mi(1, 1) = 1; mi(2, 1) = 2; mi(1, 2) = 3; mi(2, 2) = 4;
        auto c_col = mi.col(1) < 2.5;
        CHECK(static_cast<bool>(c_col(1)) && static_cast<bool>(c_col(2)));

        ptr_array<int, 1> pi;
        pi.bind_to(iv);
        auto c_ptr = pi < 2.5;
        CHECK(static_cast<bool>(c_ptr(1)) && static_cast<bool>(c_ptr(2)) && !static_cast<bool>(c_ptr(3)));

        arr<RecI1, 1> rcmp(2);
        rcmp(1) = {2, f2c_l4(F2C_LOGICAL_TRUE_4), {2.0f, 0.0f}};
        rcmp(2) = {3, f2c_l4(0), {2.0f, 1.0f}};
        auto pvc = part_ref(rcmp, [](RecI1& r) -> f2c_i1& { return r.v; });
        auto c_pv = pvc < 2.5;
        CHECK(static_cast<bool>(c_pv(1)) && !static_cast<bool>(c_pv(2)));

        // COMPLEX == double promotion (no truncation to float!)
        arr<f2c_c8, 1> c8a(2);
        c8a(1) = f2c_c8{1.0f, 0.0f};
        c8a(2) = f2c_c8{1.0f, 0.0f};
        auto c_eq_d = c8a == (1.0 + 1.0e-12);
        CHECK(!static_cast<bool>(c_eq_d(1)));

        // Character array vs literal with embedded NUL (const S& preserves array bound!)
        arr<fstring<3>, 1> cs(2);
        cs(1) = fstring<3>("a\0b");
        cs(2) = fstring<3>("a\0c");
        auto c_nul = cs == "a\0b";
        CHECK(static_cast<bool>(c_nul(1)) && !static_cast<bool>(c_nul(2)));
    }

    // ── 6. Logical (&&, ||, !) across all containers & mixed logical kinds ──
    {
        arr<f2c_l4, 1> l4(2);
        l4(1) = f2c_l4(F2C_LOGICAL_TRUE_4); l4(2) = f2c_l4(0);
        arr<f2c_l8, 1> l8(2);
        l8(1) = f2c_l8(0); l8(2) = f2c_l8(F2C_LOGICAL_TRUE_8);

        // Mixed logical kinds arr<l4> && arr<l8> / ||
        auto m_and = l4 && l8;
        auto m_or  = l4 || l8;
        CHECK(!static_cast<bool>(m_and(1)) && !static_cast<bool>(m_and(2)));
        CHECK(static_cast<bool>(m_or(1)) && static_cast<bool>(m_or(2)));

        // fortran_array, slice_view<2>, part_ref_view, ptr_array logical ops
        f2c_l4 lraw[4] = {f2c_l4(F2C_LOGICAL_TRUE_4), f2c_l4(0),
                          f2c_l4(0), f2c_l4(F2C_LOGICAL_TRUE_4)};
        std::ptrdiff_t ext2[2] = {2, 2}, lb2[2] = {1, 1};
        auto fal = fortran_array<f2c_l4, 2>::from_contiguous(lraw, ext2, lb2);
        auto sll = fal.slice(range{1, 2, 1}, range{1, 2, 1});

        auto n_fa = !fal;
        auto n_sl = !sll;
        CHECK(!static_cast<bool>(n_fa(1, 1)) && static_cast<bool>(n_fa(2, 1)));
        CHECK(!static_cast<bool>(n_sl(1, 1)) && static_cast<bool>(n_sl(2, 1)));

        auto fa_and_s = fal && true;
        auto s_or_sl  = true || sll;
        CHECK(static_cast<bool>(fa_and_s(1, 1)) && !static_cast<bool>(fa_and_s(2, 1)));
        CHECK(static_cast<bool>(s_or_sl(1, 1)) && static_cast<bool>(s_or_sl(2, 1)));

        arr<RecI1, 1> r1(2);
        r1(1) = {1, f2c_l4(F2C_LOGICAL_TRUE_4), {0, 0}};
        r1(2) = {2, f2c_l4(0), {0, 0}};
        arr<RecI2, 1> r2(2);
        r2(1) = {1, f2c_l8(F2C_LOGICAL_TRUE_8)};
        r2(2) = {2, f2c_l8(F2C_LOGICAL_TRUE_8)};
        auto pf1 = part_ref(r1, [](RecI1& r) -> f2c_l4& { return r.flag; });
        auto pf2 = part_ref(r2, [](RecI2& r) -> f2c_l8& { return r.flag; });

        auto p_not = !pf1;
        auto p_and = pf1 && pf2;
        auto p_scl = pf1 || f2c_l4(F2C_LOGICAL_TRUE_4);
        CHECK(!static_cast<bool>(p_not(1)) && static_cast<bool>(p_not(2)));
        CHECK(static_cast<bool>(p_and(1)) && !static_cast<bool>(p_and(2)));
        CHECK(static_cast<bool>(p_scl(1)) && static_cast<bool>(p_scl(2)));

        ptr_array<f2c_l4, 1> pl;
        pl.bind_to(l4);
        auto pl_not = !pl;
        auto pl_and = pl && true;
        CHECK(!static_cast<bool>(pl_not(1)) && static_cast<bool>(pl_not(2)));
        CHECK(static_cast<bool>(pl_and(1)) && !static_cast<bool>(pl_and(2)));
    }

    // ── 7. Symmetry between non-_ew array_traits views and lazy _ew_* expressions ──
    // Regression probe for gap_dg_cshift_2: part_ref_view / ptr_array / slice_view<R>=2
    // paired with lazy _ew_bin / _ew_map in BOTH directions for arithmetic, comparison,
    // and logical ops (incl. rank-3 part_ref_view vs rank-3 _ew_bin).
    {
        struct Cell3 { int val; f2c_l4 ok; };
        arr<Cell3, 3> tb(2, 2, 2);
        arr<int, 3> c(2, 2, 2);
        for (int k = 1; k <= 2; ++k)
            for (int j = 1; j <= 2; ++j)
                for (int i = 1; i <= 2; ++i) {
                    const int v = i + 2 * (j - 1) + 4 * (k - 1);
                    c(i, j, k) = v;
                    tb(i, j, k) = {v * 2, f2c_l4((v % 2 == 0) ? F2C_LOGICAL_TRUE_4 : 0)};
                }
        auto pv = part_ref(tb, [](Cell3& e) -> int& { return e.val; });
        auto pv_ok = part_ref(tb, [](Cell3& e) -> f2c_l4& { return e.ok; });

        // Comparison both directions against lazy _ew_bin (c * 2)
        auto ne_lr = (pv != (c * 2));
        auto ne_rl = ((c * 2) != pv);
        auto eq_lr = (pv == (c * 2));
        auto lt_lr = (pv < (c * 2 + 1));
        auto gt_rl = ((c * 2 + 1) > pv);
        for (int i = 1; i <= 8; ++i) {
            CHECK(!static_cast<bool>(ne_lr(i)));
            CHECK(!static_cast<bool>(ne_rl(i)));
            CHECK(static_cast<bool>(eq_lr(i)));
            CHECK(static_cast<bool>(lt_lr(i)));
            CHECK(static_cast<bool>(gt_rl(i)));
        }

        // Arithmetic both directions against lazy _ew_bin
        auto add_lr = pv + (c * 2);
        auto sub_rl = (c * 2) - pv;
        CHECK_EQ(add_lr.flat_elem(0), 4);
        CHECK_EQ(add_lr.flat_elem(7), 32);
        CHECK_EQ(sub_rl.flat_elem(0), 0);
        CHECK_EQ(sub_rl.flat_elem(7), 0);

        // Logical both directions against lazy _ew_map comparison
        auto log_lr = pv_ok && ((c * 2) > 4);
        auto log_rl = ((c * 2) > 4) && pv_ok;
        CHECK(!static_cast<bool>(log_lr(1)));
        CHECK(!static_cast<bool>(log_lr(2)));
        CHECK(static_cast<bool>(log_lr(4)));
        CHECK(static_cast<bool>(log_rl(4)));

        // ptr_array and rank-2 slice_view vs lazy _ew_bin
        int raw4[4] = {2, 4, 6, 8};
        std::ptrdiff_t ext2[2] = {2, 2}, lb2[2] = {1, 1};
        auto fa2 = fortran_array<int, 2>::from_contiguous(raw4, ext2, lb2);
        auto sl2 = fa2.slice(range{1, 2, 1}, range{1, 2, 1});
        arr<int, 2> base2(2, 2);
        base2(1, 1) = 1; base2(2, 1) = 2; base2(1, 2) = 3; base2(2, 2) = 4;
        auto sl_eq = (sl2 == (base2 * 2));
        auto sl_eq_r = ((base2 * 2) == sl2);
        CHECK(static_cast<bool>(sl_eq(1, 1)) && static_cast<bool>(sl_eq(2, 2)));
        CHECK(static_cast<bool>(sl_eq_r(1, 1)) && static_cast<bool>(sl_eq_r(2, 2)));

        ptr_array<int, 2> pa2;
        pa2.bind_to(base2);
        auto pa_lt = (pa2 < (base2 * 2));
        auto pa_gt_r = ((base2 * 2) > pa2);
        CHECK(static_cast<bool>(pa_lt(1, 1)) && static_cast<bool>(pa_lt(2, 2)));
        CHECK(static_cast<bool>(pa_gt_r(1, 1)) && static_cast<bool>(pa_gt_r(2, 2)));
    }

    return rt_check::done();
}
