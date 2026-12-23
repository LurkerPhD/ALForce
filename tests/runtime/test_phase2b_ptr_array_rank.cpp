// Phase 2B probe: ptr_array<T, int Rank = 0> rank preservation, ABI layout
// parity across ranks, ranked intrinsics vs dynamic_rank guards, cross-rank
// bind_to / strided step preservation, c_f_pointer multi-dim shape, ownership /
// zero-size / zero-width CHARACTER rules, and 2-arg ASSOCIATED shape & stride
// parity across gfortran and ifort ABIs.

#include "runtime/common.h"
#include "check.h"

#include <array>
#include <cmath>
#include <cstddef>
#include <cstring>
#include <type_traits>

using namespace f2c;

template<typename Void, template<typename...> class Op, typename... Args>
struct _detect : std::false_type {};
template<template<typename...> class Op, typename... Args>
struct _detect<std::void_t<Op<Args...>>, Op, Args...> : std::true_type {};
template<template<typename...> class Op, typename... Args>
inline constexpr bool _is_detected_v = _detect<void, Op, Args...>::value;

template<typename A> using _call_minloc_dim_t = decltype(f2c::minloc<f2c_i4>(std::declval<const A&>(), 1));
template<typename A> using _call_maxloc_dim_t = decltype(f2c::maxloc<f2c_i4>(std::declval<const A&>(), 1));
template<typename A> using _call_sum_dim_t = decltype(f2c::sum(std::declval<const A&>(), 1));
template<typename A> using _call_norm2_dim_t = decltype(f2c::norm2(std::declval<const A&>(), 1));
template<typename A> using _call_maxval_dim_t = decltype(f2c::maxval(std::declval<const A&>(), 1));
template<typename A> using _call_spread_t = decltype(f2c::spread(std::declval<const A&>(), 2, 3));
template<typename A> using _call_cshift_t = decltype(f2c::cshift(std::declval<const A&>(), 1, 2));
template<typename A> using _call_transpose_t = decltype(f2c::transpose(std::declval<const A&>()));

static double add_op(const double* a, const double* b) { return *a + *b; }
template<typename A> using _call_reduce_dim_t = decltype(f2c::reduce(std::declval<const A&>(), add_op, 1));

template<typename T, int R1, int R2>
static constexpr bool same_ptr_layout() {
    using P1 = ptr_array<T, R1>;
    using P2 = ptr_array<T, R2>;
    return sizeof(P1) == sizeof(P2)
        && alignof(P1) == alignof(P2)
        && offsetof(P1, data_) == offsetof(P2, data_)
        && offsetof(P1, size_) == offsetof(P2, size_)
        && offsetof(P1, lb_) == offsetof(P2, lb_)
        && offsetof(P1, stride_) == offsetof(P2, stride_)
        && offsetof(P1, lbs_) == offsetof(P2, lbs_)
        && offsetof(P1, assoc_) == offsetof(P2, assoc_)
        && offsetof(P1, owns_) == offsetof(P2, owns_)
        && offsetof(P1, ndim_) == offsetof(P2, ndim_)
        && offsetof(P1, decl_rank_) == offsetof(P2, decl_rank_)
        && offsetof(P1, ext_) == offsetof(P2, ext_)
        && offsetof(P1, steps_) == offsetof(P2, steps_)
        && offsetof(P1, elem_) == offsetof(P2, elem_)
        && offsetof(P1, len_bound_) == offsetof(P2, len_bound_);
}

int main() {
    // ── 1. ABI / layout parity across ranks 0, 1, 2, 7 ──
    static_assert(std::is_standard_layout_v<ptr_array<double, 0>>);
    static_assert(std::is_standard_layout_v<ptr_array<double, 2>>);
    static_assert(same_ptr_layout<double, 0, 1>());
    static_assert(same_ptr_layout<double, 0, 2>());
    static_assert(same_ptr_layout<double, 0, 7>());
    static_assert(same_ptr_layout<fstring<0>, 0, 1>());
    static_assert(same_ptr_layout<fstring<0>, 0, 2>());
    static_assert(same_ptr_layout<fstring<0>, 0, 7>());

    // Rank-erased default stays dynamic_rank and triggers Phase 1 guards.
    static_assert(!_is_detected_v<_call_minloc_dim_t, ptr_array<double>>);
    static_assert(!_is_detected_v<_call_maxloc_dim_t, ptr_array<double>>);
    static_assert(!_is_detected_v<_call_sum_dim_t, ptr_array<double>>);
    static_assert(!_is_detected_v<_call_norm2_dim_t, ptr_array<double>>);
    static_assert(!_is_detected_v<_call_maxval_dim_t, ptr_array<double>>);
    static_assert(!_is_detected_v<_call_spread_t, ptr_array<double>>);
    static_assert(!_is_detected_v<_call_reduce_dim_t, ptr_array<double>>);

    // Ranked pointers are accepted by the unified protocol intrinsics.
    static_assert(_is_detected_v<_call_minloc_dim_t, ptr_array<double, 1>>);
    static_assert(_is_detected_v<_call_maxloc_dim_t, ptr_array<double, 2>>);
    static_assert(_is_detected_v<_call_sum_dim_t, ptr_array<double, 2>>);
    static_assert(_is_detected_v<_call_norm2_dim_t, ptr_array<double, 2>>);
    static_assert(_is_detected_v<_call_maxval_dim_t, ptr_array<double, 2>>);
    static_assert(_is_detected_v<_call_spread_t, ptr_array<double, 1>>);
    static_assert(_is_detected_v<_call_cshift_t, ptr_array<double, 2>>);
    static_assert(_is_detected_v<_call_transpose_t, ptr_array<double, 2>>);
    static_assert(_is_detected_v<_call_reduce_dim_t, ptr_array<double, 2>>);

    // ── 2. Ranked intrinsics on ptr_array<double, 1> and <double, 2> ──
    {
        arr<double, 1> v({5.0, 2.0, 8.0, 1.0});
        ptr_array<double, 1> p1;
        p1.bind_to(v);
        CHECK_EQ(minloc<f2c_i4>(p1, 1), 4);
        auto sp = spread(p1, 2, 3);
        CHECK_EQ(sp.extent(0), 4);
        CHECK_EQ(sp.extent(1), 3);
        CHECK_EQ(sp(2, 3), 2.0);

        // 2x3 matrix column-major:
        // [1  3  5]
        // [2  4  6]
        double raw2[] = {1.0, 2.0, 3.0, 4.0, 5.0, 6.0};
        arr<double, 2> m(raw2, std::array<int, 2>{2, 3});
        ptr_array<double, 2> p2;
        p2.bind_to(m);

        auto s1 = sum(p2, 1);
        auto s2 = sum(p2, 2);
        CHECK_EQ(s1.extent(0), 3);
        CHECK_EQ(s1(1), 3.0);
        CHECK_EQ(s1(2), 7.0);
        CHECK_EQ(s1(3), 11.0);
        CHECK_EQ(s2.extent(0), 2);
        CHECK_EQ(s2(1), 9.0);
        CHECK_EQ(s2(2), 12.0);

        auto ml = maxloc<f2c_i4>(p2, 1);
        CHECK_EQ(ml(1), 2);
        CHECK_EQ(ml(2), 2);
        CHECK_EQ(ml(3), 2);

        auto n1 = norm2(p2, 1);
        CHECK(std::fabs(n1(1) - std::sqrt(5.0)) < 1e-12);
        CHECK(std::fabs(n1(2) - 5.0) < 1e-12);

        auto mv = maxval(p2, 2);
        CHECK_EQ(mv(1), 5.0);
        CHECK_EQ(mv(2), 6.0);

        auto cs = cshift(p2, 1, 2);
        CHECK_EQ(cs(1, 1), 3.0);
        CHECK_EQ(cs(1, 2), 5.0);
        CHECK_EQ(cs(1, 3), 1.0);

        auto tr = transpose(p2);
        CHECK_EQ(tr.extent(0), 3);
        CHECK_EQ(tr.extent(1), 2);
        CHECK_EQ(tr(3, 2), 6.0);

        auto rd = reduce(p2, add_op, 1);
        CHECK_EQ(rd(1), 3.0);
        CHECK_EQ(rd(2), 7.0);
        CHECK_EQ(rd(3), 11.0);

        // to_arr() preserves rank 2; copy_owned_flat yields rank 1.
        auto owned2 = p2.to_arr();
        static_assert(std::is_same_v<decltype(owned2), arr<double, 2>>);
        CHECK_EQ(owned2.extent(0), 2);
        CHECK_EQ(owned2.extent(1), 3);
        CHECK_EQ(owned2(2, 3), 6.0);

        auto flat1 = array_traits<ptr_array<double, 2>>::copy_owned_flat(p2);
        static_assert(std::is_same_v<decltype(flat1), arr<double, 1>>);
        CHECK_EQ(flat1.extent(0), 6);
        CHECK_EQ(flat1(6), 6.0);
    }

    // ── 3. Strided 2D fstring<0> to_arr() rank preservation ──
    {
        // 3x3 array of 2-char strings: "aa","bb","cc", "dd","ee","ff", "gg","hh","ii"
        char buf[18];
        const char* init = "aabbccddeeffgghhii";
        std::memcpy(buf, init, 18);
        fstrs_view base(buf, 2, {3, 3});
        ptr_array<fstring<0>, 2> pfull;
        pfull.bind_to(base);
        CHECK_EQ(pfull.elem_len(), static_cast<std::size_t>(2));
        // Bind a strided 2x2 view manually (steps [2, 6] => "aa","cc","gg","ii").
        ptr_array<fstring<0>, 2> pstr;
        pstr.data_ = pfull.data_;
        pstr.size_ = 4;
        pstr.assoc_ = true;
        pstr.elem_ = 2;
        int e2[7] = {2, 2, 0, 0, 0, 0, 0};
        pstr.set_shape(2, e2);
        pstr.steps_[0] = 2;
        pstr.steps_[1] = 6;
        CHECK(!pstr.contiguous());

        auto arr2 = pstr.to_arr();
        static_assert(std::is_same_v<decltype(arr2), arr<fstring_dyn, 2>>);
        CHECK_EQ(arr2.extent(0), 2);
        CHECK_EQ(arr2.extent(1), 2);
        CHECK(std::string(arr2(1, 1).data(), 2) == "aa");
        CHECK(std::string(arr2(2, 1).data(), 2) == "cc");
        CHECK(std::string(arr2(1, 2).data(), 2) == "gg");
        CHECK(std::string(arr2(2, 2).data(), 2) == "ii");
    }

    // ── 4. Cross-rank bind_to, bounds remapping, and strided step copy ──
    {
        double raw[] = {10, 20, 30, 40, 50, 60};
        arr<double, 1> v(raw, std::array<int, 1>{6});
        ptr_array<double, 1> p1;
        p1.bind_to(v);

        ptr_array<double, 2> p2;
        p2.bind_to(p1);
        p2.remap_bounds({1, 1}, {2, 3});
        CHECK_EQ(p2.rank(), 2);
        CHECK_EQ(p2.extent(0), 2);
        CHECK_EQ(p2.extent(1), 3);
        CHECK_EQ(p2(2, 3), 60.0);

        // Strided 2D pointer-to-pointer bind must preserve steps_ and non-contiguity.
        double mraw[] = {1, 2, 3, 4, 5, 6, 7, 8, 9};
        arr<double, 2> m(mraw, std::array<int, 2>{3, 3});
        ptr_array<double, 2> psrc, pdst;
        ptr_array_bind_section(psrc, m({1, 3, 2}, sec::all));
        CHECK(!psrc.contiguous());
        CHECK_EQ(psrc.elem_stride(0), static_cast<ptrdiff_t>(2));
        CHECK_EQ(psrc.elem_stride(1), static_cast<ptrdiff_t>(3));

        pdst.bind_to(psrc);
        CHECK(!pdst.contiguous());
        CHECK_EQ(pdst.elem_stride(0), static_cast<ptrdiff_t>(2));
        CHECK_EQ(pdst.elem_stride(1), static_cast<ptrdiff_t>(3));
        CHECK_EQ(pdst(2, 2), 6.0);
    }

    // ── 5. c_f_pointer multi-dim shape and zero-extent safety ──
    {
        double buf[] = {1, 2, 3, 4, 5, 6};
        ptr_array<double, 2> p2;
        c_f_pointer(buf, p2, {2, 3});
        CHECK(static_cast<bool>(associated(p2)));
        CHECK_EQ(p2.extent(0), 2);
        CHECK_EQ(p2.extent(1), 3);
        CHECK_EQ(p2(1, 3), 5.0);

        arr<int, 1> shp({3, 2});
        c_f_pointer(buf, p2, shp);
        CHECK_EQ(p2.extent(0), 3);
        CHECK_EQ(p2.extent(1), 2);
        CHECK_EQ(p2(3, 2), 6.0);

        c_f_pointer(nullptr, p2, {0, 3});
        CHECK_EQ(p2.size(), static_cast<std::size_t>(0));
        CHECK_EQ(p2.extent(0), 0);
        CHECK_EQ(p2.extent(1), 3);
        CHECK(!static_cast<bool>(associated(p2)));

        // Non-null zero-extent c_f_pointer stays associated but 2-arg associated is false.
        c_f_pointer(buf, p2, {0, 3});
        CHECK(static_cast<bool>(associated(p2)));
        CHECK(!static_cast<bool>(associated(p2, p2)));
    }

    // ── 6. Ownership / deallocate / zero-length / zero-width CHARACTER ──
    {
        ptr_array<int, 2> p;
        CHECK_EQ(p.resize(2, 3), 0);
        CHECK(p.owns_);
        CHECK(static_cast<bool>(associated(p)));
        CHECK_EQ(p.deallocate(), 0);
        CHECK(!p.owns_);
        CHECK_EQ(p.ndim_, 0);
        CHECK_EQ(p.steps_[0], 0);
        CHECK(!static_cast<bool>(associated(p)));
        CHECK_EQ(p.deallocate(), 1);

        // Zero-length target is associated (1-arg T), disassociated for 2-arg (F).
        arr<int, 1> empty(0);
        ptr_array<int, 1> pe;
        pe.bind_to(empty);
        CHECK(static_cast<bool>(associated(pe)));
        CHECK(!static_cast<bool>(associated(pe, empty)));

        // Zero-width CHARACTER target: associated(p) is T, associated(p, p) is F.
        char dummy = 'x';
        fstrs_view zv(&dummy, 0, {2});
        ptr_array<fstring<0>, 1> pc0;
        pc0.bind_to(zv);
        CHECK_EQ(pc0.elem_len(), static_cast<std::size_t>(0));
        CHECK(static_cast<bool>(associated(pc0)));
        CHECK(!static_cast<bool>(associated(pc0, pc0)));
    }

    // ── 7. 2-arg ASSOCIATED shape & ABI-conditional stride parity ──
    {
        int raw[] = {1, 2, 3, 4, 5, 6};
        arr<int, 1> a(raw, std::array<int, 1>{6});
        ptr_array<int, 1> p, q;

        ptr_array_bind_section(p, a({1, 3, 2}));  // [1, 3], stride 2
        ptr_array_bind_section(q, a({1, 2}));     // [1, 2], stride 1

        CHECK(!static_cast<bool>(associated(q, a({1, 5}))));     // shape mismatch (2 vs 5) -> F on both ABIs
        CHECK(static_cast<bool>(associated(q, a({1, 2}))));      // exact match -> T
        CHECK(static_cast<bool>(associated(p, a({1, 3, 2}))));   // exact strided match -> T
#ifdef F2C_ABI_IFORT
        CHECK(static_cast<bool>(associated(p, a({1, 2}))));      // measured ifort 2021.4: T
        CHECK(static_cast<bool>(associated(p, q)));              // measured ifort 2021.4: T
#else
        CHECK(!static_cast<bool>(associated(p, a({1, 2}))));     // measured gfortran 15.2: F
        CHECK(!static_cast<bool>(associated(p, q)));             // measured gfortran 15.2: F
#endif

        // Reversed 1D section matching itself -> T on both ABIs.
        ptr_array_bind_section(p, a({3, 1, -1}));
        CHECK(static_cast<bool>(associated(p, a({3, 1, -1}))));

        // 2D strided match vs mismatch.
        int mraw[] = {1, 2, 3, 4, 5, 6, 7, 8, 9};
        arr<int, 2> m(mraw, std::array<int, 2>{3, 3});
        ptr_array<int, 2> p2;
        ptr_array_bind_section(p2, m({1, 3, 2}, sec::all));
        CHECK(static_cast<bool>(associated(p2, m({1, 3, 2}, sec::all))));
#ifdef F2C_ABI_IFORT
        CHECK(static_cast<bool>(associated(p2, m({1, 2}, sec::all))));
#else
        CHECK(!static_cast<bool>(associated(p2, m({1, 2}, sec::all))));
#endif
        // Single-element first dim (gap_dg_associated_target_2): stride in extent-1 dim is ignored.
        float traw[] = {1, 2, 3, 4, 5, 6};
        arr<float, 2> tm(traw, std::array<int, 2>{2, 3});
        ptr_array<float, 2> pt;
        ptr_array_bind_section(pt, tm({2, 1, -2}, {3, 1, -2}));
        CHECK(static_cast<bool>(associated(pt, tm({2, 2}, {3, 1, -2}))));
        CHECK(!static_cast<bool>(associated(pt, tm)));

        // Direct bind_to(null_ptr()) disassociates both ptr_array and fortran_array.
        ptr_array<int, 1> pnull;
        pnull.bind_to(a);
        CHECK(static_cast<bool>(associated(pnull)));
        pnull.bind_to(null_ptr());
        CHECK(!static_cast<bool>(associated(pnull)));

        fortran_array<int, 1> dnull;
        dnull.bind_to(a);
        CHECK(static_cast<bool>(associated(dnull)));
        dnull.bind_to(null_ptr());
        CHECK(!static_cast<bool>(associated(dnull)));
    }

    return rt_check::done();
}
