// Track 6A probe: poly_array association protocol, poly_storage_in_place truth
// table, strided write-back (farrs, fortran_array, ptr_array, part_ref_view,
// poly_bind_ptr on sections, ptr_array_bind_section from strided poly_array),
// deep-copy / unit-safe poly_clone_array & poly_alloc_array, and negative
// stride indexing under both ABIs.
#include "runtime/common.h"
#include "check.h"

#include <cstring>
#include <type_traits>

namespace {

struct InnerPart {
    f2c_i4 r = 0;
    f2c_i4 pad = 0;
};

struct OuterPart {
    InnerPart der;
};

struct ExtWithAlloc {
    f2c_i4 k = 37;
    f2c::fortran_array<f2c_i4, 1> vals;

    ExtWithAlloc() = default;
    ExtWithAlloc(const ExtWithAlloc&) = default;
    ExtWithAlloc& operator=(const ExtWithAlloc& rhs) {
        if (this == &rhs) return *this;
        k = rhs.k;
        vals = rhs.vals;
        return *this;
    }
    ExtWithAlloc& operator=(ExtWithAlloc&&) = default;
    ~ExtWithAlloc() = default;
};

void check_traits_truth_table() {
    using namespace f2c;

    static_assert(sizeof(poly_array<2>) == 416);

    auto get_r = [](OuterPart& o) -> f2c_i4& { return o.der.r; };
    using part_t = part_ref_view<arr<OuterPart, 1>, decltype(get_r)>;

    // In-place containers
    static_assert(poly_storage_in_place<arr<f2c_i4, 1>>::value);
    static_assert(poly_storage_in_place<farrs<f2c_i4, 5, 1>>::value);
    static_assert(poly_storage_in_place<farrs_view<f2c_i4, 5, 1>>::value);
    static_assert(poly_storage_in_place<fortran_array<f2c_i4, 1>>::value);
    static_assert(poly_storage_in_place<fortran_array<fstring<0>, 1>>::value);
    static_assert(poly_storage_in_place<ptr_array<f2c_i4, 1>>::value);
    static_assert(poly_storage_in_place<ptr_array<fstring<0>, 1>>::value);
    static_assert(poly_storage_in_place<poly_array<1>>::value);
    static_assert(poly_storage_in_place<poly_array<1, ExtWithAlloc>>::value);
    static_assert(poly_storage_in_place<part_t>::value);

    // Out-of-place views, sections, and lazy expressions
    static_assert(!poly_storage_in_place<fstrs_view>::value);
    static_assert(!poly_storage_in_place<arr<f2c_i4, 2>::col_proxy>::value);
    static_assert(!poly_storage_in_place<arr<f2c_i4, 2>::row_proxy>::value);
    static_assert(!poly_storage_in_place<arrs_section<f2c_i4, 2>>::value);
    static_assert(!poly_storage_in_place<fortran_array<f2c_i4, 2>::slice_view<1>>::value);
    static_assert(!poly_storage_in_place<_ew_neg<_ew_sec<f2c_i4, 1>>>::value);
}

void check_farrs_in_place_writeback() {
    f2c::farrs<f2c_i4, 5, 1> fa;
    for (int i = 1; i <= 5; ++i) fa(i) = i * 10;

    auto i4_tag = f2c::poly_tag_scalar<f2c_i4, f2c::poly_integer, 4>();
    auto v = f2c::poly_array_view<1>(fa, i4_tag, {static_cast<ptrdiff_t>(1)});
    CHECK(v.data() == fa.data());
    CHECK(v.contiguous());
    CHECK_EQ(v.elem_stride(), static_cast<ptrdiff_t>(1));

    auto tv = v.view<f2c_i4>();
    tv(3) = 333;
    CHECK_EQ(fa(3), 333);

    f2c::farrs_view<f2c_i4, 5, 1> fv(fa.data());
    auto vv = f2c::poly_array_view<1>(fv, i4_tag, {static_cast<ptrdiff_t>(1)});
    CHECK(vv.data() == fa.data());
    auto tvv = vv.view<f2c_i4>();
    tvv(5) = 555;
    CHECK_EQ(fa(5), 555);
}

void check_strided_fortran_array_writeback() {
    f2c_i4 buf[10];
    for (int i = 0; i < 10; ++i) buf[i] = i + 1;
    auto i4_tag = f2c::poly_tag_scalar<f2c_i4, f2c::poly_integer, 4>();

    // Positive stride 3: elements buf[0], buf[3], buf[6], buf[9] (1, 4, 7, 10)
    auto dpos = f2c::fortran_array<f2c_i4, 1>::from_view(
        buf, {static_cast<ptrdiff_t>(4)}, {static_cast<ptrdiff_t>(1)}, 3);
    CHECK_EQ(f2c::elem_stride_of(dpos), static_cast<ptrdiff_t>(3));

    auto vpos = f2c::poly_array_view<1>(dpos, i4_tag, {static_cast<ptrdiff_t>(1)});
    CHECK(!vpos.contiguous());
    CHECK_EQ(vpos.elem_stride(), static_cast<ptrdiff_t>(3));
    CHECK_EQ(vpos.elem_stride(0), static_cast<ptrdiff_t>(3));
    CHECK_EQ(*static_cast<const f2c_i4*>(vpos.element(3).data), 7);

    auto tvpos = vpos.view<f2c_i4>();
    tvpos(2) = 400;
    tvpos(4) = 1000;
    CHECK_EQ(buf[3], 400);
    CHECK_EQ(buf[9], 1000);
    CHECK_EQ(buf[1], 2);
    CHECK_EQ(buf[2], 3);

    // Negative stride -2: elements buf[8], buf[6], buf[4], buf[2] (9, 7, 5, 3)
    auto dneg = f2c::fortran_array<f2c_i4, 1>::from_view(
        buf + 8, {static_cast<ptrdiff_t>(4)}, {static_cast<ptrdiff_t>(1)}, -2);
    CHECK_EQ(f2c::elem_stride_of(dneg), static_cast<ptrdiff_t>(-2));

    auto vneg = f2c::poly_array_view<1>(dneg, i4_tag, {static_cast<ptrdiff_t>(1)});
    CHECK(!vneg.contiguous());
    CHECK_EQ(vneg.elem_stride(), static_cast<ptrdiff_t>(-2));
    CHECK_EQ(*static_cast<const f2c_i4*>(vneg.element(1).data), 9);
    CHECK_EQ(*static_cast<const f2c_i4*>(vneg.element(3).data), 5);
    CHECK_EQ(*static_cast<const f2c_i4*>(vneg.element(4).data), 3);

    auto tvneg = vneg.view<f2c_i4>();
    tvneg(3) = 500;
    CHECK_EQ(buf[4], 500);
    CHECK_EQ(buf[5], 6);
}

void check_ptr_array_and_part_ref_association() {
    auto i4_tag = f2c::poly_tag_scalar<f2c_i4, f2c::poly_integer, 4>();

    f2c::arr<f2c_i4, 1> a(10);
    for (int i = 1; i <= 10; ++i) a(i) = i;
    f2c::ptr_array<f2c_i4, 1> p;
    f2c::ptr_array_bind_section(p, a({1, 10, 3}));
    auto vp = f2c::poly_array_view<1>(p, i4_tag, {static_cast<ptrdiff_t>(1)});
    CHECK(!vp.contiguous());
    CHECK_EQ(vp.elem_stride(), static_cast<ptrdiff_t>(3));
    vp.view<f2c_i4>()(2) = 44;
    CHECK_EQ(a(4), 44);
    CHECK_EQ(a(2), 2);

    f2c::arr<OuterPart, 1> base(4);
    for (int i = 1; i <= 4; ++i) {
        base(i).der.r = i * 10;
        base(i).der.pad = -i;
    }
    auto get_r = [](OuterPart& o) -> f2c_i4& { return o.der.r; };
    f2c::part_ref_view<f2c::arr<OuterPart, 1>, decltype(get_r)> pref(base, get_r);
    auto vpref = f2c::poly_array_view<1>(pref, i4_tag, {static_cast<ptrdiff_t>(1)});
    CHECK(!vpref.contiguous());
    CHECK_EQ(vpref.elem_stride(), static_cast<ptrdiff_t>(2));
    auto tvpref = vpref.view<f2c_i4>();
    CHECK_EQ(tvpref(1), 10);
    CHECK_EQ(tvpref(3), 30);
    tvpref(3) = 300;
    CHECK_EQ(base(3).der.r, 300);
    CHECK_EQ(base(3).der.pad, -3);
}

void check_poly_bind_ptr_on_sections() {
    auto i4_tag = f2c::poly_tag_scalar<f2c_i4, f2c::poly_integer, 4>();

    // Bind directly to fortran_array::slice_view (stride 2)
    f2c_i4 raw[6] = {10, 20, 30, 40, 50, 60};
    auto fa = f2c::fortran_array<f2c_i4, 1>::from_view(
        raw, {static_cast<ptrdiff_t>(6)}, {static_cast<ptrdiff_t>(1)}, 1);
    auto sv = fa.slice(f2c::range{1, 6, 2}); // 10, 30, 50
    f2c::poly_array<1> pa;
    f2c::poly_bind_ptr(pa, sv, i4_tag);
    CHECK(!pa.owns);
    CHECK(!pa.contiguous());
    CHECK_EQ(pa.elem_stride(), static_cast<ptrdiff_t>(2));
    CHECK_EQ(pa.extent(0), static_cast<size_t>(3));
    CHECK_EQ(*static_cast<const f2c_i4*>(pa.element(2).data), 30);
    pa.view<f2c_i4>()(2) = 305;
    CHECK_EQ(raw[2], 305);
    CHECK_EQ(raw[1], 20);

    // Bind directly to arrs_section (stride 2)
    f2c_i4 raw2[6] = {1, 2, 3, 4, 5, 6};
    int off[] = {0};
    int step[] = {2};
    int cnt[] = {3};
    int ext[] = {6};
    f2c::arrs_section<f2c_i4, 1> sec(raw2, off, step, cnt, ext);
    f2c::poly_array<1> pa2;
    f2c::poly_bind_ptr(pa2, sec, i4_tag);
    CHECK(!pa2.owns);
    CHECK(!pa2.contiguous());
    CHECK_EQ(pa2.elem_stride(), static_cast<ptrdiff_t>(2));
    CHECK_EQ(pa2.extent(0), static_cast<size_t>(3));
    pa2.view<f2c_i4>()(3) = 55;
    CHECK_EQ(raw2[4], 55);
    CHECK_EQ(raw2[3], 4);
}

void check_ptr_array_bind_section_from_poly_array() {
    auto i4_tag = f2c::poly_tag_scalar<f2c_i4, f2c::poly_integer, 4>();
    f2c::arr<f2c_i4, 1> src({10, 20, 30, 40, 50, 60});
    f2c::poly_array<1> pa;
    pa.assign_from(src, i4_tag);

    // Positive stride 2: pa(1:6:2) -> 10, 30, 50
    f2c::ptr_array<f2c_i4, 1> ppos;
    f2c::poly_bind_ptr_section(ppos, pa, 1, 6, 2);
    CHECK(!ppos.contiguous());
    CHECK_EQ(ppos.elem_stride(), static_cast<ptrdiff_t>(2));
    CHECK_EQ(ppos.extent(0), 3);
    CHECK_EQ(ppos(1), 10);
    CHECK_EQ(ppos(2), 30);
    CHECK_EQ(ppos(3), 50);
    ppos(2) = 333;
    CHECK_EQ(*static_cast<const f2c_i4*>(pa.element(3).data), 333);
    CHECK_EQ(*static_cast<const f2c_i4*>(pa.element(2).data), 20);

    // Negative stride -2: pa(5:1:-2) -> 50, 333, 10
    f2c::ptr_array<f2c_i4, 1> pneg;
    f2c::poly_bind_ptr_section(pneg, pa, 5, 1, -2);
    CHECK(!pneg.contiguous());
    CHECK_EQ(pneg.elem_stride(), static_cast<ptrdiff_t>(-2));
    CHECK_EQ(pneg.extent(0), 3);
    CHECK_EQ(pneg(1), 50);
    CHECK_EQ(pneg(2), 333);
    CHECK_EQ(pneg(3), 10);
    pneg(1) = 555;
    CHECK_EQ(*static_cast<const f2c_i4*>(pa.element(5).data), 555);

    // Direct ptr_array_bind_section from a sliced poly_array
    auto sl = pa.slice({5, 1, -2});
    CHECK_EQ(*static_cast<const f2c_i4*>(sl.element(1).data), 555);
    CHECK_EQ(*static_cast<const f2c_i4*>(sl.element(2).data), 333);
    CHECK_EQ(*static_cast<const f2c_i4*>(sl.element(3).data), 10);
    f2c::ptr_array<f2c_i4, 1> psl;
    f2c::ptr_array_bind_section(psl, sl);
    CHECK(!psl.contiguous());
    CHECK_EQ(psl.elem_stride(), static_cast<ptrdiff_t>(-2));
    CHECK_EQ(psl(2), 333);
    psl(3) = 111;
    CHECK_EQ(*static_cast<const f2c_i4*>(pa.element(1).data), 111);

    pa.deallocate();
}

void check_assign_poly_deep_copy_and_strided_clone() {
    // 1) Derived type with allocatable component: assign_from -> assign_poly
    auto ext_tag = f2c::poly_tag_derived<ExtWithAlloc>();
    f2c::arr<ExtWithAlloc, 1> src_ext(2);
    for (int i = 1; i <= 2; ++i) {
        src_ext(i).k = 100 * i;
        src_ext(i).vals.resize(3);
        src_ext(i).vals(1) = i * 10 + 1;
        src_ext(i).vals(2) = i * 10 + 2;
        src_ext(i).vals(3) = i * 10 + 3;
    }

    f2c::poly_array<1, ExtWithAlloc> orig;
    orig.assign_from(src_ext, ext_tag);
    // Clean source allocatables after assign_from (deep copy check)
    src_ext(1).vals.deallocate();
    src_ext(2).vals.deallocate();

    f2c::poly_array<1, ExtWithAlloc> copy;
    copy.assign_poly(orig);
    CHECK(copy.owns);
    CHECK(copy.contiguous());
    CHECK_EQ(copy.extent(0), static_cast<size_t>(2));
    CHECK(copy.flat_elem(0).vals.base() != orig.flat_elem(0).vals.base());
    CHECK(copy.flat_elem(1).vals.base() != orig.flat_elem(1).vals.base());

    // Mutate and release original; copy must remain intact
    orig.flat_elem(0).vals(1) = -999;
    orig.reset_elements();
    orig.deallocate();

    CHECK_EQ(copy.flat_elem(0).k, 100);
    CHECK_EQ(copy.flat_elem(0).vals(1), 11);
    CHECK_EQ(copy.flat_elem(0).vals(3), 13);
    CHECK_EQ(copy.flat_elem(1).k, 200);
    CHECK_EQ(copy.flat_elem(1).vals(2), 22);
    copy.reset_elements();
    copy.deallocate();

    // 2) Strided clone (positive stride 3 and negative stride -2)
    auto i4_tag = f2c::poly_tag_scalar<f2c_i4, f2c::poly_integer, 4>();
    f2c::arr<f2c_i4, 1> nums({1, 2, 3, 4, 5, 6, 7, 8, 9, 10});
    f2c::poly_array<1> base;
    base.assign_from(nums, i4_tag);

    auto sl_pos = base.slice({1, 10, 3}); // 1, 4, 7, 10
    f2c::poly_array<1> dense_pos = sl_pos.clone();
    CHECK(dense_pos.owns);
    CHECK(dense_pos.contiguous());
    CHECK_EQ(dense_pos.elem_stride(), static_cast<ptrdiff_t>(1));
    CHECK_EQ(dense_pos.extent(0), static_cast<size_t>(4));
    auto dpv = dense_pos.view<f2c_i4>();
    CHECK_EQ(dpv(1), 1);
    CHECK_EQ(dpv(2), 4);
    CHECK_EQ(dpv(3), 7);
    CHECK_EQ(dpv(4), 10);

    auto sl_neg = base.slice({7, 1, -2}); // 7, 5, 3, 1
    f2c::poly_array<1> dense_neg = sl_neg.clone();
    CHECK(dense_neg.owns);
    CHECK(dense_neg.contiguous());
    CHECK_EQ(dense_neg.elem_stride(), static_cast<ptrdiff_t>(1));
    CHECK_EQ(dense_neg.extent(0), static_cast<size_t>(4));
    auto dnv = dense_neg.view<f2c_i4>();
    CHECK_EQ(dnv(1), 7);
    CHECK_EQ(dnv(2), 5);
    CHECK_EQ(dnv(3), 3);
    CHECK_EQ(dnv(4), 1);

    // Negative-stride element_as & flat_elem_desc
    CHECK_EQ(*sl_neg.element_as<f2c_i4>(2).data, 5);
    CHECK_EQ(*static_cast<const f2c_i4*>(sl_neg.flat_elem_desc(2).data), 3);

    base.deallocate();
    dense_pos.deallocate();
    dense_neg.deallocate();

    // 3) CHARACTER poly_array assign_poly (dense + strided)
    auto ch_tag = f2c::poly_tag_scalar<char, f2c::poly_character, 1>();
    char raw_ch[] = "aaabbbcccdddeee";
    f2c::fstrs_view cv(raw_ch, 3, {5});
    f2c::poly_array<1> cbase;
    cbase.assign_from(cv, ch_tag, 3);
    CHECK_EQ(cbase.len, static_cast<size_t>(3));
    CHECK_EQ(cbase.extent(0), static_cast<size_t>(5));

    f2c::poly_array<1> ccopy;
    ccopy.assign_poly(cbase);
    CHECK(ccopy.contiguous());
    CHECK(std::memcmp(ccopy.element(1).data, "aaa", 3) == 0);
    CHECK(std::memcmp(ccopy.element(5).data, "eee", 3) == 0);

    auto csl = cbase.slice({5, 1, -2}); // eee, ccc, aaa
    f2c::poly_array<1> cstrided = csl.clone();
    CHECK(cstrided.contiguous());
    CHECK_EQ(cstrided.extent(0), static_cast<size_t>(3));
    CHECK(std::memcmp(cstrided.element(1).data, "eee", 3) == 0);
    CHECK(std::memcmp(cstrided.element(2).data, "ccc", 3) == 0);
    CHECK(std::memcmp(cstrided.element(3).data, "aaa", 3) == 0);

    cbase.deallocate();
    ccopy.deallocate();
    cstrided.deallocate();
}

void check_2d_strided_reversed_deep_copy_and_bind() {
    auto i4_tag = f2c::poly_tag_scalar<f2c_i4, f2c::poly_integer, 4>();

    // 1) 2D strided (2, 2) with strides (1, 4): simulates a(1:2, :) on a(4, 2)
    f2c_i4 buf[8] = {1, 2, 3, 4, 5, 6, 7, 8};
    f2c::poly_array<2> v;
    v._data = buf;
    v.type = i4_tag;
    v.len = 0;
    v._ext[0] = 2;
    v._ext[1] = 2;
    v._lb[0] = 1;
    v._lb[1] = 1;
    const ptrdiff_t st_pos[2] = {1, 4};
    v._set_strides(st_pos, 2);
    v.has_lower = true;
    v.owns = false;

    CHECK(!v.contiguous());
    CHECK_EQ(v.elem_stride(0), static_cast<ptrdiff_t>(1));
    CHECK_EQ(v.elem_stride(1), static_cast<ptrdiff_t>(4));

    auto x = v.view<f2c_i4>();
    CHECK_EQ(x(1, 1), 1);
    CHECK_EQ(x(2, 1), 2);
    CHECK_EQ(x(1, 2), 5);
    CHECK_EQ(x(2, 2), 6);
    x(1, 2) = 99;
    CHECK_EQ(buf[4], 99);
    CHECK_EQ(buf[2], 3);
    CHECK_EQ(buf[3], 4);
    CHECK_EQ(buf[5], 6);
    CHECK_EQ(buf[6], 7);
    CHECK_EQ(buf[7], 8);
    buf[4] = 5;

    // 2) Reversed 2nd dim (2, 2) with strides (1, -4) and non-1 lower bounds {-1, 10}
    // Start at buf[4] (5): ( -1, 10) -> 5, (0, 10) -> 6, (-1, 11) -> 1, (0, 11) -> 2
    f2c::poly_array<2> vr;
    vr._data = buf + 4;
    vr.type = i4_tag;
    vr.len = 0;
    vr._ext[0] = 2;
    vr._ext[1] = 2;
    vr._lb[0] = -1;
    vr._lb[1] = 10;
    const ptrdiff_t st_rev[2] = {1, -4};
    vr._set_strides(st_rev, 2);
    vr.has_lower = true;
    vr.owns = false;

    CHECK(!vr.contiguous());
    CHECK_EQ(vr.elem_stride(0), static_cast<ptrdiff_t>(1));
    CHECK_EQ(vr.elem_stride(1), static_cast<ptrdiff_t>(-4));
    auto xr = vr.view<f2c_i4>();
    CHECK_EQ(xr(-1, 10), 5);
    CHECK_EQ(xr(0, 10), 6);
    CHECK_EQ(xr(-1, 11), 1);
    CHECK_EQ(xr(0, 11), 2);
    xr(-1, 11) = 222;
    CHECK_EQ(buf[0], 222);
    CHECK_EQ(buf[2], 3);
    CHECK_EQ(buf[4], 5);

    // 3) ptr_array_bind_section(ptr_array, poly_array) preserves 2D strides (1, 4)
    f2c::ptr_array<f2c_i4, 2> pv;
    f2c::ptr_array_bind_section(pv, v);
    CHECK_EQ(pv.steps_[0], 1);
    CHECK_EQ(pv.steps_[1], 4);
    CHECK_EQ(pv(1, 2), 5);
    pv(1, 2) = 555;
    CHECK_EQ(buf[4], 555);
    CHECK_EQ(buf[2], 3);

    // 4) Deep-copy independence via clone() and assign_poly() on 2D strided
    //    poly_array<2, ExtWithAlloc>
    auto ext_tag = f2c::poly_tag_derived<ExtWithAlloc>();
    ExtWithAlloc src_buf[8];
    for (int i = 0; i < 8; ++i) {
        src_buf[i].k = (i + 1) * 10;
        src_buf[i].vals.resize(2);
        src_buf[i].vals(1) = i + 101;
        src_buf[i].vals(2) = i + 201;
    }
    f2c::poly_array<2, ExtWithAlloc> ev;
    ev._data = src_buf;
    ev.type = ext_tag;
    ev.len = 0;
    ev._ext[0] = 2;
    ev._ext[1] = 2;
    ev._lb[0] = 1;
    ev._lb[1] = 1;
    ev._set_strides(st_pos, 2);
    ev.has_lower = true;
    ev.owns = false;

    f2c::poly_array<2, ExtWithAlloc> ecl = ev.clone();
    f2c::poly_array<2, ExtWithAlloc> eas;
    eas.assign_poly(ev);

    // Mutate and free source allocatables; cloned/assigned copies must stay intact
    src_buf[4].k = -999;
    src_buf[4].vals(1) = -888;
    for (int i = 0; i < 8; ++i) src_buf[i].vals.deallocate();

    CHECK(ecl.owns);
    CHECK(ecl.contiguous());
    CHECK_EQ(ecl.flat_elem(0).k, 10);
    CHECK_EQ(ecl.flat_elem(1).k, 20);
    CHECK_EQ(ecl.flat_elem(2).k, 50);
    CHECK_EQ(ecl.flat_elem(2).vals(1), 105);
    CHECK_EQ(ecl.flat_elem(3).k, 60);
    CHECK_EQ(ecl.flat_elem(3).vals(2), 206);

    CHECK(eas.owns);
    CHECK(eas.contiguous());
    CHECK_EQ(eas.flat_elem(2).k, 50);
    CHECK_EQ(eas.flat_elem(2).vals(1), 105);
    CHECK_EQ(eas.flat_elem(3).vals(2), 206);

    ecl.reset_elements();
    ecl.deallocate();
    eas.reset_elements();
    eas.deallocate();
}

void check_phase_b_sections_char_view_and_ptr_slice() {
    auto i4_tag = f2c::poly_tag_scalar<f2c_i4, f2c::poly_integer, 4>();
    auto ch_tag = f2c::poly_tag_scalar<char, f2c::poly_character, 1>();

    // 1) poly_array_view<2> and assign_from on arr<f2c_i4, 2> sections
    //    (must stay clean under -O3 -Werror=array-bounds).
    f2c::arr<f2c_i4, 2> mat(4, 2);
    for (int i = 0; i < 8; ++i) mat.flat_elem(i) = i + 1;

    auto sec2d = mat({1, 2}, f2c::sec::all);
    auto r2 = f2c::value_of<2>(sec2d);
    CHECK_EQ(r2.extent(0), 2);
    CHECK_EQ(r2.extent(1), 2);
    CHECK_EQ(r2(1, 2), 5);

    auto pv2 = f2c::poly_array_view<2>(sec2d, i4_tag, {1, 1});
    CHECK(!pv2.owns);
    CHECK(!pv2.contiguous());
    CHECK_EQ(pv2.extent(0), static_cast<size_t>(2));
    CHECK_EQ(pv2.extent(1), static_cast<size_t>(2));
    CHECK_EQ(pv2.elem_stride(0), static_cast<ptrdiff_t>(1));
    CHECK_EQ(pv2.elem_stride(1), static_cast<ptrdiff_t>(4));
    pv2.view<f2c_i4>()(1, 2) = 91;
    CHECK_EQ(mat(1, 2), 91);
    CHECK_EQ(mat(3, 1), 3);
    mat(1, 2) = 5;

    // Explicit assign_from on a 2D section must keep shape (2, 2) and copy densely.
    f2c::poly_array<2> assigned;
    assigned.assign_from(sec2d, i4_tag);
    CHECK(assigned.owns);
    CHECK(assigned.contiguous());
    CHECK_EQ(assigned.extent(0), static_cast<size_t>(2));
    CHECK_EQ(assigned.extent(1), static_cast<size_t>(2));
    CHECK_EQ(assigned.view<f2c_i4>()(1, 2), 5);
    assigned.deallocate();

    // Rank-reducing section mat(1, :) -> poly_array_view<1>
    auto sec1d = mat(1, f2c::sec::all);
    auto pv1 = f2c::poly_array_view<1>(sec1d, i4_tag, {1});
    CHECK(!pv1.owns);
    CHECK_EQ(pv1.extent(0), static_cast<size_t>(2));
    CHECK_EQ(pv1.elem_stride(0), static_cast<ptrdiff_t>(4));
    CHECK_EQ(pv1.view<f2c_i4>()(2), 5);

    // Reversed section mat(2:1:-1, :)
    auto secrev = mat({2, 1, -1}, f2c::sec::all);
    auto pvr = f2c::poly_array_view<2>(secrev, i4_tag, {1, 1});
    CHECK(!pvr.owns);
    CHECK_EQ(pvr.extent(0), static_cast<size_t>(2));
    CHECK_EQ(pvr.extent(1), static_cast<size_t>(2));
    CHECK_EQ(pvr.elem_stride(0), static_cast<ptrdiff_t>(-1));
    CHECK_EQ(pvr.elem_stride(1), static_cast<ptrdiff_t>(4));
    CHECK_EQ(pvr.view<f2c_i4>()(1, 1), 2);
    CHECK_EQ(pvr.view<f2c_i4>()(2, 2), 5);

    // Zero-sized sections matching native gfortran/ifort stride-product rule
    auto sec0 = mat({2, 1}, f2c::sec::all);
    auto pv0 = f2c::poly_array_view<2>(sec0, i4_tag, {1, 1});
    CHECK_EQ(pv0.extent(0), static_cast<size_t>(0));
    CHECK_EQ(pv0.extent(1), static_cast<size_t>(2));
    CHECK(!pv0.contiguous());
    auto sec0_c = mat(f2c::sec::all, {2, 1});
    auto pv0_c = f2c::poly_array_view<2>(sec0_c, i4_tag, {1, 1});
    CHECK_EQ(pv0_c.extent(0), static_cast<size_t>(4));
    CHECK_EQ(pv0_c.extent(1), static_cast<size_t>(0));
    CHECK(pv0_c.contiguous());

    // 2) Slicing a strided ptr_array<f2c_i4, 2> obtained from poly_array::view()
    f2c_i4 buf[8] = {1, 2, 3, 4, 5, 6, 7, 8};
    auto fa = f2c::fortran_array<f2c_i4, 2>::from_strides(buf, {2, 2}, {1, 1}, {1, 4});
    auto va = f2c::poly_array_view<2>(fa, i4_tag, {1, 1});
    auto px = va.view<f2c_i4>();
    auto col = px(f2c::sec::all, 2);
    CHECK_EQ(col.flat_elem(0), 5);
    col = 99;
    CHECK_EQ(buf[4], 99);
    CHECK_EQ(buf[5], 99);
    CHECK_EQ(buf[2], 3);
    CHECK_EQ(buf[3], 4);
    auto rect = px({1, 2}, {2, 2});
    rect = 77;
    CHECK_EQ(buf[4], 77);
    CHECK_EQ(buf[5], 77);
    CHECK_EQ(buf[2], 3);
    CHECK_EQ(buf[3], 4);

    // Reversed 2nd dim with non-1 lower bounds on ptr_array slice
    f2c_i4 buf_r[8] = {1, 2, 3, 4, 5, 6, 7, 8};
    auto far = f2c::fortran_array<f2c_i4, 2>::from_strides(buf_r + 4, {2, 2}, {-1, 10}, {1, -4});
    auto var = f2c::poly_array_view<2>(far, i4_tag, {-1, 10});
    auto pxr = var.view<f2c_i4>();
    auto rcol = pxr(f2c::sec::all, 11);
    CHECK_EQ(rcol.flat_elem(0), 1);
    CHECK_EQ(rcol.flat_elem(1), 2);
    rcol = 55;
    CHECK_EQ(buf_r[0], 55);
    CHECK_EQ(buf_r[1], 55);
    CHECK_EQ(buf_r[4], 5);

    // 3) poly_array::char_view() on 2D strided/reversed/non-1-lbound and
    //    poly_array_view<2> on 2D strided & zero-sized fstrs_view
    char cdata[] = "aaabbbcccdddeeefffggghhh";
    f2c::fstrs_view cv(cdata, 3, {2, 2}, {-1, 10});
    const ptrdiff_t cbs[2] = {3, 12};
    cv.set_byte_strides(cbs, 2);
    auto pcv = f2c::poly_array_view<2>(cv, ch_tag);
    CHECK(!pcv.owns);
    CHECK(!pcv.contiguous());
    CHECK_EQ(pcv.len, static_cast<size_t>(3));
    CHECK_EQ(pcv.extent(0), static_cast<size_t>(2));
    CHECK_EQ(pcv.extent(1), static_cast<size_t>(2));
    CHECK_EQ(pcv.lbound(0), static_cast<ptrdiff_t>(-1));
    CHECK_EQ(pcv.lbound(1), static_cast<ptrdiff_t>(10));
    CHECK_EQ(pcv.elem_stride(0), static_cast<ptrdiff_t>(1));
    CHECK_EQ(pcv.elem_stride(1), static_cast<ptrdiff_t>(4));
    auto chars = pcv.char_view();
    CHECK(chars(-1, 11) == "eee");
    chars(-1, 11) = "XYZ";
    CHECK(std::memcmp(cdata + 12, "XYZ", 3) == 0);
    CHECK(std::memcmp(cdata + 6, "ccc", 3) == 0);

    // Reversed char_view
    f2c::poly_array<2> cpr;
    cpr._data = cdata + 12;
    cpr.type = ch_tag;
    cpr.len = 3;
    cpr._ext[0] = 2;
    cpr._ext[1] = 2;
    cpr._lb[0] = 1;
    cpr._lb[1] = 1;
    const ptrdiff_t crst[2] = {1, -4};
    cpr._set_strides(crst, 2);
    cpr.has_lower = true;
    cpr.owns = false;
    auto rchars = cpr.char_view();
    CHECK(rchars(1, 2) == "aaa");
    rchars(1, 2) = "QQQ";
    CHECK(std::memcmp(cdata, "QQQ", 3) == 0);
    CHECK(std::memcmp(cdata + 6, "ccc", 3) == 0);

    // Zero-sized fstrs_view preserves declared LEN
    f2c::fstrs_view cv0(cdata, 3, {0, 2});
    CHECK_EQ(f2c::poly_first_elem_len(cv0), static_cast<size_t>(3));
}

}  // namespace

int main() {
    check_traits_truth_table();
    check_farrs_in_place_writeback();
    check_strided_fortran_array_writeback();
    check_ptr_array_and_part_ref_association();
    check_poly_bind_ptr_on_sections();
    check_ptr_array_bind_section_from_poly_array();
    check_assign_poly_deep_copy_and_strided_clone();
    check_2d_strided_reversed_deep_copy_and_bind();
    check_phase_b_sections_char_view_and_ptr_slice();
    return rt_check::done();
}
