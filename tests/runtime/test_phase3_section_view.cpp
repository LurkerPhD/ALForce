// Phase 3 probe: unified f2c::section_view_1d<T, ParentRank, Contiguous>.
// Verifies alias identity, zero-stride Contiguous=true layout/capabilities,
// (start, count, stride) constructor order on non-square 3x5 matrices,
// cross-view & overlapping copy semantics, ptr_array::slice and
// ptr_array_bind_section, mixed-view arithmetic / compound assignment /
// Phase 1 intrinsics, and non-trivially-copyable fstring_dyn safety.

#include "runtime/common.h"
#include "check.h"

#include <array>
#include <cmath>
#include <type_traits>

using namespace f2c;

template<typename T, typename = void>
struct _has_stride_member : std::false_type {};
template<typename T>
struct _has_stride_member<T, std::void_t<decltype(std::declval<const T&>()._stride)>>
    : std::true_type {};

int main() {
    // ── 1. Alias identity, layout, and array_traits capabilities ──
    static_assert(std::is_same_v<arr<double, 2>::col_proxy, section_view_1d<double, 2, true>>);
    static_assert(std::is_same_v<arr<double, 2>::row_proxy, section_view_1d<double, 2, false>>);
    static_assert(std::is_same_v<arr<double, 2>::range_proxy, section_view_1d<double, 2, false>>);
    static_assert(std::is_same_v<arr<double, 2>::slice_proxy, section_view_1d<double, 2, false>>);
    static_assert(std::is_same_v<ptr_array<double, 2>::slice_view, section_view_1d<double, 2, false>>);

    static_assert(!_has_stride_member<arr<double, 2>::col_proxy>::value);
    static_assert(_has_stride_member<arr<double, 2>::row_proxy>::value);
    static_assert(sizeof(section_view_1d<double, 2, true>) == 2 * sizeof(void*));
    static_assert(is_f2c_contiguous_static_v<arr<double, 2>::col_proxy>);
    static_assert(is_f2c_has_data_v<arr<double, 2>::col_proxy>);
    static_assert(!is_f2c_contiguous_static_v<arr<double, 2>::row_proxy>);
    static_assert(!is_f2c_has_data_v<arr<double, 2>::row_proxy>);
    static_assert(f2c_parent_rank_v<arr<double, 2>::col_proxy> == 2);
    static_assert(f2c_result_rank_v<arr<double, 2>::col_proxy> == 1);

    // ── 2. Non-square 3x5 arr<double, 2> row/col/partial sections ──
    {
        arr<double, 2> a(3, 5);
        for (int j = 1; j <= 5; ++j)
            for (int i = 1; i <= 3; ++i)
                a(i, j) = 10.0 * j + i;

        auto r2 = a.row(2);
        CHECK_EQ(r2.size(), 5);
        CHECK_EQ(r2.elem_stride(0), 3);
        CHECK_EQ(r2(1), 12.0);
        CHECK_EQ(r2(5), 52.0);

        auto c4 = a.col(4);
        CHECK_EQ(c4.size(), 3);
        CHECK_EQ(c4.elem_stride(0), 1);
        CHECK_EQ(c4(1), 41.0);
        CHECK_EQ(c4(3), 43.0);

        auto r2_part = a.row(2, range{2, 4, 1});
        CHECK_EQ(r2_part.size(), 3);
        CHECK_EQ(r2_part(1), 22.0);
        CHECK_EQ(r2_part(3), 42.0);

        auto r2_step = a.row(2, range{1, 5, 2});
        CHECK_EQ(r2_step.size(), 3);
        CHECK_EQ(r2_step.elem_stride(0), 6);
        CHECK_EQ(r2_step(1), 12.0);
        CHECK_EQ(r2_step(2), 32.0);
        CHECK_EQ(r2_step(3), 52.0);

        auto c3_step = a.col(3, range{1, 3, 2});
        CHECK_EQ(c3_step.size(), 2);
        CHECK_EQ(c3_step.elem_stride(0), 2);
        CHECK_EQ(c3_step(1), 31.0);
        CHECK_EQ(c3_step(2), 33.0);
    }

    // ── 3. Non-square 3x5 fortran_array<double, 2> with non-1 lower bounds ──
    {
        double raw[15];
        for (int j = 0; j < 5; ++j)
            for (int i = 0; i < 3; ++i)
                raw[j * 3 + i] = 100.0 * (j + 10) + (i + 2);
        std::ptrdiff_t ext[2] = {3, 5};
        std::ptrdiff_t lbs[2] = {2, 10};
        auto d = fortran_array<double, 2>::from_contiguous(raw, ext, lbs);

        auto dr = d.row(3);
        CHECK_EQ(dr.size(), 5);
        CHECK_EQ(dr.elem_stride(0), 3);
        CHECK_EQ(dr(1), 1003.0);
        CHECK_EQ(dr(5), 1403.0);

        auto dc = d.col(12);
        CHECK_EQ(dc.size(), 3);
        CHECK_EQ(dc.elem_stride(0), 1);
        CHECK_EQ(dc(1), 1202.0);
        CHECK_EQ(dc(3), 1204.0);

        auto drp = d.row(3, range{11, 14, 1});
        CHECK_EQ(drp.size(), 4);
        CHECK_EQ(drp(1), 1103.0);
        CHECK_EQ(drp(4), 1403.0);

        auto dcp = d.col(11, range{2, 4, 2});
        CHECK_EQ(dcp.size(), 2);
        CHECK_EQ(dcp.elem_stride(0), 2);
        CHECK_EQ(dcp(1), 1102.0);
        CHECK_EQ(dcp(2), 1104.0);
    }

    // ── 4. Cross-view assignment & overlapping / reversed slice copies ──
    {
        arr<double, 2> a(3, 3), b(3, 3);
        for (int j = 1; j <= 3; ++j)
            for (int i = 1; i <= 3; ++i) {
                a(i, j) = 10.0 * j + i;
                b(i, j) = 100.0 * j + i;
            }
        a.col(1) = a.row(2);
        CHECK_EQ(a(1, 1), 12.0);
        CHECK_EQ(a(2, 1), 22.0);
        CHECK_EQ(a(3, 1), 32.0);

        a.row(1) = b.col(3);
        CHECK_EQ(a(1, 1), 301.0);
        CHECK_EQ(a(1, 2), 302.0);
        CHECK_EQ(a(1, 3), 303.0);

        // Self-assignment keeps values intact.
        a.row(2) = a.row(2);
        CHECK_EQ(a(2, 1), 22.0);
        CHECK_EQ(a(2, 2), 22.0);
        CHECK_EQ(a(2, 3), 32.0);

        arr<double, 1> v({1, 2, 3, 4, 5});
        v.slice({2, 5}) = v.slice({1, 4});
        CHECK_EQ(v(1), 1.0);
        CHECK_EQ(v(2), 1.0);
        CHECK_EQ(v(3), 2.0);
        CHECK_EQ(v(4), 3.0);
        CHECK_EQ(v(5), 4.0);

        arr<double, 1> vr({1, 2, 3, 4});
        vr.slice({1, 4}) = vr.slice_stride(range{4, 1, -1});
        CHECK_EQ(vr(1), 4.0);
        CHECK_EQ(vr(2), 3.0);
        CHECK_EQ(vr(3), 2.0);
        CHECK_EQ(vr(4), 1.0);

        // Col-to-col copy (memmove path).
        arr<double, 2> mc(4, 2);
        for (int i = 1; i <= 4; ++i) { mc(i, 1) = i * 1.0; mc(i, 2) = -1.0; }
        mc.col(2) = mc.col(1);
        for (int i = 1; i <= 4; ++i) CHECK_EQ(mc(i, 2), i * 1.0);
    }

    // ── 5. ptr_array::slice and ptr_array_bind_section ──
    {
        arr<double, 1> base({10, 20, 30, 40, 50});
        ptr_array<double, 1> p;
        p.bind_to(base);
        p.slice({2, 5}) = p.slice({1, 4});
        CHECK_EQ(base(1), 10.0);
        CHECK_EQ(base(2), 10.0);
        CHECK_EQ(base(3), 20.0);
        CHECK_EQ(base(4), 30.0);
        CHECK_EQ(base(5), 40.0);

        arr<double, 2> m(3, 3);
        for (int j = 1; j <= 3; ++j)
            for (int i = 1; i <= 3; ++i)
                m(i, j) = 10.0 * j + i;
        ptr_array<double, 1> pc, pr;
        ptr_array_bind_section(pc, m.col(2));
        CHECK_EQ(pc.size(), static_cast<std::size_t>(3));
        CHECK_EQ(pc.elem_stride(0), static_cast<ptrdiff_t>(1));
        CHECK_EQ(pc(2), 22.0);

        ptr_array_bind_section(pr, m.row(2));
        CHECK_EQ(pr.size(), static_cast<std::size_t>(3));
        CHECK_EQ(pr.elem_stride(0), static_cast<ptrdiff_t>(3));
        CHECK_EQ(pr(2), 22.0);
        CHECK_EQ(pr(3), 32.0);
    }

    // ── 6. Mixed-view arithmetic, compound ops, and Phase 1 intrinsics ──
    {
        arr<double, 2> a(3, 3), b(3, 3);
        for (int j = 1; j <= 3; ++j)
            for (int i = 1; i <= 3; ++i) {
                a(i, j) = 1.0 * i + 10.0 * j;
                b(i, j) = 2.0 * i;
            }
        auto s = a.col(1) + a.row(2);
        CHECK_EQ(s(1), 11.0 + 12.0);
        CHECK_EQ(s(2), 12.0 + 22.0);
        CHECK_EQ(s(3), 13.0 + 32.0);

        auto sc = 2.0 * a.col(1);
        CHECK_EQ(sc(1), 22.0);
        CHECK_EQ(sc(3), 26.0);

        auto df = a.col(1) - b.col(1);
        CHECK_EQ(df(1), 9.0);
        CHECK_EQ(df(3), 7.0);

        a.col(1) += 5.0;
        CHECK_EQ(a(1, 1), 16.0);
        CHECK_EQ(a(3, 1), 18.0);
        a.row(2) -= b.col(1);
        CHECK_EQ(a(2, 1), 15.0);
        CHECK_EQ(a(2, 2), 18.0);
        CHECK_EQ(a(2, 3), 26.0);

        CHECK_EQ(sum(a.col(2)), 21.0 + 18.0 + 23.0);
        CHECK_EQ(sum(a.row(2)), 15.0 + 18.0 + 26.0);
        CHECK_EQ(dot_product(a.col(1), a.row(2)), 16.0 * 15.0 + 15.0 * 18.0 + 18.0 * 26.0);
    }

    // ── 7. Non-trivially-copyable fstring_dyn view copy (ASan-safe) ──
    {
        arr<fstring_dyn, 1> s(4);
        s.resize_each(5);
        s(1) = "alpha";
        s(2) = "beta";
        s(3) = "gamma";
        s(4) = "delta";
        s.slice({2, 4}) = s.slice({1, 3});
        CHECK(s(1) == "alpha");
        CHECK(s(2) == "alpha");
        CHECK(s(3) == "beta");
        CHECK(s(4) == "gamma");
    }

    // ── 8. Derived type with defaulted copy ctor & deep-copy operator= (gap_dg_alloc_comp_assign_1) ──
    {
        struct DeepAssign {
            int storage = 0;
            int* ptr = &storage;
            DeepAssign() = default;
            DeepAssign(const DeepAssign&) = default;  // intentionally shallow
            DeepAssign& operator=(const DeepAssign& rhs) {
                if (this == &rhs) return *this;
                *ptr = *rhs.ptr;
                return *this;
            }
        };
        arr<DeepAssign, 1> y(3);
        y(1).storage = 10; y(2).storage = 20; y(3).storage = 30;
        // Overlapping shift: y(2:3) = y(1:2) must capture values via operator=, not shallow copy ctor.
        y.slice({2, 3}) = y.slice({1, 2});
        CHECK_EQ(*y(1).ptr, 10);
        CHECK_EQ(*y(2).ptr, 10);
        CHECK_EQ(*y(3).ptr, 20);
    }

    return rt_check::done();
}
