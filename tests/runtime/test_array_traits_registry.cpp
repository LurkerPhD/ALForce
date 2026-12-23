// Phase 1a probe: closed non-intrusive f2c::array_traits<A> protocol registry.
// Verifies registration, non-array exclusions, layout/ABI preservation, nested
// proxy lookup (Probe D), parent vs result rank split (Probes A/B), character
// element count vs length (Probe A), shallow borrow vs copy_owned_flat
// (Probes A/K), and legacy predicate truth-table parity (Probe C).

#include "runtime/common.h"
#include "check.h"

#include <type_traits>

int main() {
    using namespace f2c;

    // ── Closed registry: non-arrays stay false ──
    static_assert(!is_f2c_array_v<int>);
    static_assert(!is_f2c_array_v<double>);
    static_assert(!is_f2c_array_v<f2c_c8>);
    static_assert(!is_f2c_array_v<f2c_c16>);
    static_assert(!is_f2c_array_v<f2c_l4>);
    static_assert(!is_f2c_array_v<scalar_ptr<double>>);
    static_assert(!is_f2c_array_v<fstring<8>>);
    static_assert(!is_f2c_array_v<fstring_view>);
    static_assert(!is_f2c_array_v<fstring_dyn>);
    static_assert(!is_f2c_array_v<fortran_char>);

    // ── Registered containers, views, proxies, and lazy expressions ──
    static_assert(is_f2c_array_v<arr<double, 1>>);
    static_assert(is_f2c_array_v<arr<double, 2>>);
    static_assert(is_f2c_array_v<farrs<double, 3, 3, 1, 1>>);
    static_assert(is_f2c_array_v<farrs_view<double, 3, 3, 1, 1>>);
    static_assert(is_f2c_array_v<fixed_arr<int, 4>>);
    static_assert(is_f2c_array_v<arrs_section<int, 2>>);
    static_assert(is_f2c_array_v<arr<int, 2>::row_proxy>);
    static_assert(is_f2c_array_v<arr<int, 2>::col_proxy>);
    static_assert(is_f2c_array_v<arr<int, 2>::range_proxy>);
    static_assert(is_f2c_array_v<arr<int, 2>::slice_proxy>);
    static_assert(is_f2c_array_v<fortran_array<double, 2>>);
    static_assert(is_f2c_array_v<fortran_array<double, 0>>);
    static_assert(is_f2c_array_v<fortran_array<double, 2>::slice_view<1>>);
    static_assert(is_f2c_array_v<fortran_array<fstring<0>, 1>>);
    static_assert(is_f2c_array_v<ptr_array<int>>);
    static_assert(is_f2c_array_v<ptr_array<int>::slice_view>);
    static_assert(is_f2c_array_v<fstrs_view>);
    static_assert(is_f2c_array_v<fstrs_view::section>);
    static_assert(is_f2c_array_v<elem_substr_view<fstrs_view::section>>);
    static_assert(is_f2c_array_v<poly_array<2>>);
    static_assert(is_f2c_array_v<poly_array<0>>);
    static_assert(is_f2c_array_v<_ew_sec<double, 2>>);
    static_assert(is_f2c_array_v<vector_subscript_proxy<arr<int, 2>>>);

    struct pair_t { int a; double b; };
    auto get_a = [](pair_t& p) -> int& { return p.a; };
    using part_t = part_ref_view<arr<pair_t, 1>, decltype(get_a)>;
    static_assert(is_f2c_array_v<part_t>);
    static_assert(std::is_same_v<f2c_elem_t<part_t>, int>);
    static_assert(is_f2c_section_v<part_t>);
    static_assert(!is_f2c_has_data_v<part_t>);

    // ── Rank / capability invariants ──
    static_assert(f2c_parent_rank_v<arrs_section<int, 2>> == 2);
    static_assert(f2c_result_rank_v<arrs_section<int, 2>> == dynamic_rank);
    static_assert(f2c_result_rank_v<fortran_array<double, 2>::slice_view<1>> == 1);
    static_assert(f2c_result_rank_v<fortran_array<double, 0>> == dynamic_rank);
    static_assert(f2c_result_rank_v<ptr_array<int>> == dynamic_rank);
    static_assert(is_f2c_array_v<ptr_array<int, 1>>);
    static_assert(f2c_parent_rank_v<ptr_array<int, 1>> == 1);
    static_assert(f2c_result_rank_v<ptr_array<int, 1>> == 1);
    static_assert(is_f2c_has_data_v<ptr_array<int, 1>>);
    static_assert(is_f2c_writable_v<ptr_array<int, 1>>);
    static_assert(is_f2c_array_v<ptr_array<double, 2>>);
    static_assert(f2c_parent_rank_v<ptr_array<double, 2>> == 2);
    static_assert(f2c_result_rank_v<ptr_array<double, 2>> == 2);
    static_assert(is_f2c_has_data_v<ptr_array<double, 2>>);
    static_assert(is_f2c_writable_v<ptr_array<double, 2>>);
    static_assert(is_f2c_array_v<ptr_array<fstring<0>, 2>>);
    static_assert(f2c_parent_rank_v<ptr_array<fstring<0>, 2>> == 2);
    static_assert(f2c_result_rank_v<ptr_array<fstring<0>, 2>> == 2);
    static_assert(!is_f2c_has_data_v<ptr_array<fstring<0>, 2>>);
    static_assert(!is_f2c_writable_v<ptr_array<fstring<0>, 2>>);
    static_assert(std::is_same_v<f2c_elem_t<ptr_array<fstring<0>, 2>>, fstring_dyn>);
    static_assert(f2c_result_rank_v<fstrs_view> == dynamic_rank);
    static_assert(std::is_same_v<f2c_elem_t<fstrs_view>, fstring_dyn>);
    static_assert(!is_f2c_has_data_v<fstrs_view>);
    static_assert(std::is_same_v<f2c_elem_t<fortran_array<fstring<0>, 1>>, fstring_dyn>);
    static_assert(!is_f2c_has_data_v<fortran_array<fstring<0>, 1>>);
    static_assert(is_f2c_contiguous_static_v<arr<int, 2>::col_proxy>);
    static_assert(is_f2c_has_data_v<arr<int, 2>::col_proxy>);
    static_assert(!is_f2c_contiguous_static_v<arr<int, 2>::row_proxy>);
    static_assert(!is_f2c_has_data_v<arr<int, 2>::row_proxy>);
    static_assert(!is_f2c_has_data_v<poly_array<2>>);
    static_assert(!is_f2c_writable_v<poly_array<2>>);

    // ── Zero layout/ABI perturbation ──
    static_assert(std::is_standard_layout_v<fortran_array<double, 2>>);
    static_assert(std::is_standard_layout_v<farrs<double, 3, 3, 1, 1>>);
    static_assert(sizeof(farrs<double, 3, 3, 1, 1>) == 9 * sizeof(double));
    static_assert(sizeof(farrs_view<double, 3, 3, 1, 1>) == sizeof(double*));
    static_assert(sizeof(farrs<int, 0, 1>) == sizeof(int));
#ifdef F2C_ABI_IFORT
    static_assert(sizeof(fortran_array<int, 2>) == 96);
#else
    static_assert(sizeof(fortran_array<int, 2>) == 88);
#endif
    static_assert(sizeof(poly_array<2>) == 288);

    // ── Probe B: parent rank vs result rank on arrs_section ──
    using sec2_traits = array_traits<arrs_section<int, 2>>;
    int b[] = {1, 2, 3, 4, 5, 6};
    int off[] = {0, 0}, step[] = {0, 2}, cnt[] = {1, 3}, ext[] = {2, 3};
    arrs_section<int, 2> sec(b, off, step, cnt, ext);
    CHECK_EQ(sec2_traits::runtime_rank(sec), 1);
    CHECK_EQ(sec2_traits::size(sec), static_cast<std::size_t>(3));
    CHECK_EQ(sec2_traits::extent(sec, 0), static_cast<std::ptrdiff_t>(3));
    CHECK_EQ(sec2_traits::flat_elem(sec, 0), 1);
    CHECK_EQ(sec2_traits::flat_elem(sec, 1), 3);
    CHECK_EQ(sec2_traits::flat_elem(sec, 2), 5);

    // ── Probe A: fstrs_view element count vs string length ──
    char ch[28] = {};
    fstrs_view str(ch, 7, {2, 2});
    CHECK_EQ(array_traits<fstrs_view>::runtime_rank(str), 2);
    CHECK_EQ(array_traits<fstrs_view>::size(str), static_cast<std::size_t>(4));
    CHECK_EQ(array_traits<fstrs_view>::extent(str, 0), static_cast<std::ptrdiff_t>(2));
    CHECK_EQ(array_traits<fstrs_view>::extent(str, 1), static_cast<std::ptrdiff_t>(2));

    // ── Probes A/K: stride-2 view, shallow copy vs copy_owned_flat ──
    using arr1_traits = array_traits<arr<double, 1>>;
    double buf[] = {3.0, 99.0, 4.0, 99.0, 5.0, 99.0};
    arr<double, 1> v(buf, {3}, {1}, 2);
    CHECK(!arr1_traits::runtime_contiguous(v));
    CHECK_EQ(arr1_traits::flat_elem(v, 0), 3.0);
    CHECK_EQ(arr1_traits::flat_elem(v, 1), 4.0);
    CHECK_EQ(arr1_traits::flat_elem(v, 2), 5.0);

    arr<double, 1> shallow = v;
    shallow.flat_elem(0) = 6.0;
    CHECK_EQ(buf[0], 6.0);
    buf[0] = 3.0;

    arr<double, 1> owned = arr1_traits::copy_owned_flat(v);
    CHECK(owned.data() != buf);
    owned.flat_elem(0) = 42.0;
    CHECK_EQ(buf[0], 3.0);
    CHECK_EQ(owned.flat_elem(1), 4.0);
    CHECK_EQ(owned.flat_elem(2), 5.0);

    // ── Phase 1d: closed array_traits capability checks & char scalar trait ──
    static_assert(is_f2c_char_scalar_v<fstring<8>>);
    static_assert(is_f2c_char_scalar_v<fstring_view>);
    static_assert(is_f2c_char_scalar_v<fstring_dyn>);
    static_assert(is_f2c_char_scalar_v<fortran_char>);
    static_assert(!is_f2c_char_scalar_v<fstrs_view>);
    static_assert(!is_f2c_char_scalar_v<int>);

    auto check_caps = [](bool is_arr, bool has_dat, bool is_sec,
                         bool wa, bool wd, bool ws) {
        CHECK_EQ(is_arr, wa);
        CHECK_EQ(has_dat, wd);
        CHECK_EQ(is_sec, ws);
    };
    check_caps(is_f2c_array_v<arr<int, 1>>, is_f2c_has_data_v<arr<int, 1>>,
               is_f2c_section_v<arr<int, 1>>, true, true, false);
    check_caps(is_f2c_array_v<fortran_array<int, 2>>, is_f2c_has_data_v<fortran_array<int, 2>>,
               is_f2c_section_v<fortran_array<int, 2>>, true, true, false);
    check_caps(is_f2c_array_v<fstrs_view>, is_f2c_has_data_v<fstrs_view>,
               is_f2c_section_v<fstrs_view>, true, false, false);
    check_caps(is_f2c_array_v<arrs_section<int, 1>>, is_f2c_has_data_v<arrs_section<int, 1>>,
               is_f2c_section_v<arrs_section<int, 1>>, true, false, true);
    check_caps(is_f2c_array_v<arr<int, 2>::col_proxy>, is_f2c_has_data_v<arr<int, 2>::col_proxy>,
               is_f2c_section_v<arr<int, 2>::col_proxy>, true, true, true);
    check_caps(is_f2c_array_v<ptr_array<int>>, is_f2c_has_data_v<ptr_array<int>>,
               is_f2c_section_v<ptr_array<int>>, true, true, false);

    int ewb[] = {3, 4, 5, 6};
    int ewo[] = {0}, ews[] = {1}, ewc[] = {4}, ewe[] = {4};
    arrs_section<int, 1> ews_sec(ewb, ewo, ews, ewc, ewe);
    auto ew_expr = ews_sec * 0.5;
    using ew_t = decltype(ew_expr);
    static_assert(is_f2c_array_v<ew_t>);
    static_assert(is_f2c_lazy_expr_v<ew_t>);
    static_assert(std::is_same_v<ew_t::value_type, double>);
    static_assert(f2c_result_rank_v<ew_t> == 1);
    CHECK_EQ(ew_expr.flat_elem(0), 1.5);
    check_caps(is_f2c_array_v<ew_t>, is_f2c_has_data_v<ew_t>,
               is_f2c_lazy_expr_v<ew_t>, true, false, true);

    return rt_check::done();
}
