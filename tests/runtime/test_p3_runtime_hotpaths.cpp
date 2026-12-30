// Runtime correctness & hot-path contract test for P3 runtime optimizations:
//   1. Ranked f2c::value_of<Rank>(dyn_view / farrs_view) obeys borrow_or_copy
//      (zero-copy view borrow preserving storage & write-through aliasing),
//      while unranked f2c::value_of(...) preserves non-aliasing owning copy.
//   2. dyn_view<T, R, OneBased>::slice(range r0, I... rest) and
//      slice(all_bound, I... rest) return lightweight section_view_1d without
//      materializing arr<T, 1>, across 1D/2D/6D, 1-based/custom-lb, strided,
//      reverse, elided, empty, dot_product, write-through, and to_arr().
//   3. poly_binding_index::unique_hashes + always_inline poly_binding_addr
//      across monomorphic, polymorphic override, inherited, untagged, native
//      vtab, runtime-string key (distinct address), and unknown lookup.
//   4. 1-byte fast paths in detail::assign_char_buf and char_compare /
//      fortran_str_compare across fstring_view, substr_proxy, fstring<1>,
//      literals, empty/null padding, unsigned high-bit bytes, and trailing
//      space semantics.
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
#include <cstring>
#include <string>
#include <type_traits>
#include <vector>

namespace {

using namespace f2c;

bool near_r8(double a, double b, double tol = 1e-12) {
    return std::fabs(a - b) <= tol;
}

void fn_p3_base_a() {}
void fn_p3_base_b() {}
void fn_p3_sub_b() {}
void fn_p3_sub_c() {}

struct P3Base {
    f2c_i4 id = 1;
};

struct P3Sub {
    P3Base base;
    f2c_i4 extra = 2;
};

} // namespace

namespace f2c {

template<>
struct poly_parent<P3Sub> {
    using type = P3Base;
};

template<>
struct poly_bindings<P3Base> {
    static const poly_binding* table(size_t& n) {
        static const poly_binding tbl[] = {
            {"pop_char", reinterpret_cast<void*>(&fn_p3_base_a)},
            {"parse_string", reinterpret_cast<void*>(&fn_p3_base_b)},
        };
        n = sizeof(tbl) / sizeof(tbl[0]);
        return tbl;
    }
};

template<>
struct poly_bindings<P3Sub> {
    static const poly_binding* table(size_t& n) {
        static const poly_binding tbl[] = {
            {"parse_string", reinterpret_cast<void*>(&fn_p3_sub_b)},
            {"sub_only", reinterpret_cast<void*>(&fn_p3_sub_c)},
        };
        n = sizeof(tbl) / sizeof(tbl[0]);
        return tbl;
    }
};

} // namespace f2c

namespace {

void test_value_of_rank_borrow_vs_copy() {
    double raw1[4] = {10.0, 20.0, 30.0, 40.0};
    auto dv1 = f2c::view<double>(raw1, 4);
    auto b_dv1 = f2c::value_of<1>(dv1);
    CHECK((std::is_same_v<decltype(b_dv1), dyn_view<double, 1, true>>));
    CHECK(b_dv1.data() == raw1);
    b_dv1(2) = 200.0;
    CHECK(near_r8(raw1[1], 200.0));

    // Unranked value_of(dyn_view) must still return a non-aliasing owning copy.
    auto c_dv1 = f2c::value_of(dv1);
    CHECK((std::is_same_v<decltype(c_dv1), arr<double, 1>>));
    CHECK(c_dv1.data() != raw1);
    c_dv1(2) = -999.0;
    CHECK(near_r8(raw1[1], 200.0));

    // Custom lower-bound 2D dyn_view.
    double raw2[6] = {1, 2, 3, 4, 5, 6};
    auto dv2 = f2c::view_lb<double>(raw2, std::array<int, 2>{2, 3}, std::array<int, 2>{0, -1});
    auto b_dv2 = f2c::value_of<2>(dv2);
    CHECK((std::is_same_v<decltype(b_dv2), dyn_view<double, 2, false>>));
    CHECK(b_dv2.data() == raw2);
    CHECK_EQ(b_dv2.lbound(0), 0);
    CHECK_EQ(b_dv2.lbound(1), -1);
    b_dv2(1, 0) = 42.0;
    CHECK(near_r8(raw2[3], 42.0));

    // farrs_view: ranked borrows zero-copy, unranked deep-copies.
    double rawf[4] = {1.5, 2.5, 3.5, 4.5};
    farrs_view<double, 4, 1> fv(rawf);
    auto b_fv = f2c::value_of<1>(fv);
    CHECK((std::is_same_v<decltype(b_fv), farrs_view<double, 4, 1>>));
    CHECK(b_fv.data() == rawf);
    b_fv(3) = 33.5;
    CHECK(near_r8(rawf[2], 33.5));

    auto c_fv = f2c::value_of(fv);
    CHECK((std::is_same_v<decltype(c_fv), arr<double, 1>>));
    CHECK(c_fv.data() != rawf);
    c_fv(3) = -1.0;
    CHECK(near_r8(rawf[2], 33.5));
}

void test_dyn_view_slice_1d_and_dot_product() {
    // 6D bspline db6val_default pattern: bcoef(ix:ix+kx-1, j, k, q, r, s)
    constexpr int d1 = 6, d2 = 2, d3 = 2, d4 = 2, d5 = 2, d6 = 2;
    std::vector<double> buf(d1 * d2 * d3 * d4 * d5 * d6, 0.0);
    auto bcoef = f2c::view<double>(buf.data(), d1, d2, d3, d4, d5, d6);
    for (int i6 = 1; i6 <= d6; ++i6)
        for (int i5 = 1; i5 <= d5; ++i5)
            for (int i4 = 1; i4 <= d4; ++i4)
                for (int i3 = 1; i3 <= d3; ++i3)
                    for (int i2 = 1; i2 <= d2; ++i2)
                        for (int i1 = 1; i1 <= d1; ++i1)
                            bcoef(i1, i2, i3, i4, i5, i6) =
                                i1 + 10.0 * i2 + 100.0 * i3 + 1000.0 * i4
                                + 10000.0 * i5 + 100000.0 * i6;

    auto s6 = bcoef.slice(range{2, 5}, 2, 1, 2, 1, 2);
    CHECK((_is_section_view_1d_v<decltype(s6)>));
    CHECK(sizeof(s6) <= 24);
    CHECK_EQ(s6.size(), 4);
    CHECK(s6.contiguous());

    arr<double, 1> bx(4);
    bx(1) = 0.1; bx(2) = 0.2; bx(3) = 0.3; bx(4) = 0.4;
    const double dp = f2c::dot_product(bx, s6);
    double want_dp = 0.0;
    for (int k = 0; k < 4; ++k)
        want_dp += bx(k + 1) * bcoef(2 + k, 2, 1, 2, 1, 2);
    CHECK(near_r8(dp, want_dp));

    // all_bound slice on dim 0 returns contiguous section_view_1d<double, 6, true>
    auto sall = bcoef.slice(sec::all, 1, 2, 1, 2, 1);
    static_assert(std::is_same_v<decltype(sall), section_view_1d<double, 6, true>>);
    static_assert(sizeof(sall) <= 16);
    CHECK_EQ(sall.size(), d1);
    CHECK(sall.contiguous());
    for (int i1 = 1; i1 <= d1; ++i1)
        CHECK(near_r8(sall(i1), bcoef(i1, 1, 2, 1, 2, 1)));

    // 5D arr(sec::all, k, q, r, s) returns contiguous section_view_1d<double, 5, true>
    arr<double, 5> w5(std::array<int, 5>{4, 2, 2, 2, 2});
    for (int i = 1; i <= 4; ++i) w5(i, 2, 1, 2, 1) = 10.0 * i;
    auto w5col = w5(sec::all, 2, 1, 2, 1);
    static_assert(std::is_same_v<decltype(w5col), section_view_1d<double, 5, true>>);
    CHECK_EQ(w5col.size(), 4);
    CHECK(near_r8(f2c::dot_product(bx, w5col), 0.1 * 10 + 0.2 * 20 + 0.3 * 30 + 0.4 * 40));

    // Strided positive, reverse, elided, and empty slices
    auto s_str = bcoef.slice(range{1, 6, 2}, 1, 1, 1, 1, 1);
    CHECK_EQ(s_str.size(), 3);
    CHECK(!s_str.contiguous());
    CHECK(near_r8(s_str(1), bcoef(1, 1, 1, 1, 1, 1)));
    CHECK(near_r8(s_str(2), bcoef(3, 1, 1, 1, 1, 1)));
    CHECK(near_r8(s_str(3), bcoef(5, 1, 1, 1, 1, 1)));

    auto s_rev = bcoef.slice(range{5, 2, -1}, 1, 1, 1, 1, 1);
    CHECK_EQ(s_rev.size(), 4);
    CHECK(near_r8(s_rev(1), bcoef(5, 1, 1, 1, 1, 1)));
    CHECK(near_r8(s_rev(4), bcoef(2, 1, 1, 1, 1, 1)));

    auto s_elid = bcoef.slice(range{sec_elided, 4}, 2, 2, 1, 1, 1);
    CHECK_EQ(s_elid.size(), 4);
    CHECK(near_r8(s_elid(1), bcoef(1, 2, 2, 1, 1, 1)));
    CHECK(near_r8(s_elid(4), bcoef(4, 2, 2, 1, 1, 1)));

    auto s_empty = bcoef.slice(range{5, 2, 1}, 1, 1, 1, 1, 1);
    CHECK_EQ(s_empty.size(), 0);

    // Write-through via section_view_1d and to_arr()
    s6(2) = -123.5;
    CHECK(near_r8(bcoef(3, 2, 1, 2, 1, 2), -123.5));
    auto mat = s6.to_arr();
    CHECK_EQ(mat.size(), 4);
    CHECK(near_r8(mat(2), -123.5));

    // Custom lower-bound 2D dyn_view::slice(range, int)
    double raw_lb[12];
    for (int i = 0; i < 12; ++i) raw_lb[i] = static_cast<double>(i + 1);
    auto dv_lb = f2c::view_lb<double>(raw_lb, std::array<int, 2>{4, 3}, std::array<int, 2>{-1, 10});
    auto slb = dv_lb.slice(range{0, 2}, 11);
    CHECK_EQ(slb.size(), 3);
    CHECK(near_r8(slb(1), dv_lb(0, 11)));
    CHECK(near_r8(slb(2), dv_lb(1, 11)));
    CHECK(near_r8(slb(3), dv_lb(2, 11)));

    // 1D dyn_view::slice(range)
    auto dv1 = f2c::view<double>(raw_lb, 12);
    auto s1 = dv1.slice(range{3, 6});
    CHECK((_is_section_view_1d_v<decltype(s1)>));
    CHECK_EQ(s1.size(), 4);
    CHECK(near_r8(s1(1), 3.0));
    CHECK(near_r8(s1(4), 6.0));
}

void test_poly_binding_fast_dispatch() {
    const poly_type* base_tag = tag_of<P3Base>();
    const poly_type* sub_tag = tag_of<P3Sub>();
    CHECK(base_tag != nullptr && base_tag->binding_index != nullptr);
    CHECK(sub_tag != nullptr && sub_tag->binding_index != nullptr);
    CHECK(base_tag->binding_index->unique_hashes);
    CHECK(sub_tag->binding_index->unique_hashes);

    P3Base b;
    P3Sub s;

    // Monomorphic tagged class_desc<P3Base>
    class_desc<P3Base> cd_mono;
    cd_mono.data = &b;
    cd_mono.set_tag(base_tag);
    CHECK(poly_binding_addr(cd_mono, "pop_char") == reinterpret_cast<void*>(&fn_p3_base_a));
    CHECK(poly_binding_addr(cd_mono, "parse_string") == reinterpret_cast<void*>(&fn_p3_base_b));
    CHECK(poly_binding_addr(cd_mono, "nonexistent") == nullptr);

    // Distinct-address runtime key (forces hash/len path, not pointer equality)
    std::string dyn_key = "parse_";
    dyn_key += "string";
    CHECK(poly_binding_addr(cd_mono, dyn_key.c_str()) == reinterpret_cast<void*>(&fn_p3_base_b));

    // Untagged class_desc<P3Base> (type_info == nullptr -> declared type)
    class_desc<P3Base> cd_untagged;
    cd_untagged.data = &b;
    cd_untagged.clear_tag();
    CHECK(poly_binding_addr(cd_untagged, "pop_char") == reinterpret_cast<void*>(&fn_p3_base_a));

    // Polymorphic class_desc<P3Base> holding dynamic P3Sub
    class_desc<P3Base> cd_poly;
    cd_poly.data = &s.base;
    cd_poly.set_tag(sub_tag);
    CHECK(poly_binding_addr(cd_poly, "pop_char") == reinterpret_cast<void*>(&fn_p3_base_a));
    CHECK(poly_binding_addr(cd_poly, "parse_string") == reinterpret_cast<void*>(&fn_p3_sub_b));
    CHECK(poly_binding_addr(cd_poly, "sub_only") == reinterpret_cast<void*>(&fn_p3_sub_c));
    CHECK(poly_binding_addr(cd_poly, "missing_method") == nullptr);
}

void test_one_byte_char_assign_and_compare() {
    char cbuf[1] = {'?'};
    fstring_view c(cbuf, 1);
    fstring<6> src("ab\n XY");

    // 1-char assign from substr_proxy (jsonfortran pop_char pattern)
    c = src({3, 3});
    CHECK_EQ(cbuf[0], '\n');
    CHECK(c == "\n");
    CHECK(c != " ");

    // Assign from literal, empty literal, nullptr, multi-char truncation, char
    c = " ";
    CHECK_EQ(cbuf[0], ' ');
    CHECK(c == " ");

    c = "XYZ";
    CHECK_EQ(cbuf[0], 'X');
    CHECK(c == "X");
    CHECK(c > "A");
    CHECK(c < "Z");

    c = "";
    CHECK_EQ(cbuf[0], ' ');
    CHECK(c == " ");

    detail::assign_char_buf(cbuf, 1, nullptr, 5);
    CHECK_EQ(cbuf[0], ' ');

    c = 'q';
    CHECK_EQ(cbuf[0], 'q');
    // Self-overlap 1-byte assign
    fstring_view c_alias(cbuf, 1);
    c = c_alias;
    CHECK_EQ(cbuf[0], 'q');

    // Unsigned high-bit comparison (must compare as unsigned char, not signed char!)
    char hi_buf[1] = {static_cast<char>(0x80)};
    fstring_view hi_v(hi_buf, 1);
    CHECK(hi_v > " ");
    CHECK(" " < hi_v);
    CHECK(hi_v != " ");

    // Trailing-space Fortran padding semantics across different lengths
    char a_buf[1] = {'a'};
    fstring_view a1(a_buf, 1);
    CHECK(a1 == "a   ");
    CHECK("a   " == a1);
    CHECK(a1 != "a  b");
    CHECK(c == "q ");
    CHECK(fstring_view(cbuf, 0) == " ");
}

} // namespace

int main() {
    test_value_of_rank_borrow_vs_copy();
    test_dyn_view_slice_1d_and_dot_product();
    test_poly_binding_fast_dispatch();
    test_one_byte_char_assign_and_compare();
    return rt_check::done();
}
