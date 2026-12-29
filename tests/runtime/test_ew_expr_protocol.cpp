#include "runtime/common.h"
#include "check.h"
#include <cmath>
#include <complex>
#include <type_traits>

using namespace f2c;

static bool near(double a, double b, double tol = 1e-12) {
    return std::fabs(a - b) <= tol;
}

static arrs_section<double, 2> make_temp_sec(double* b) {
    int off[] = {0, 0};
    int step[] = {1, 3};
    int cnt[] = {2, 2};
    int ext[] = {3, 2};
    return arrs_section<double, 2>(b, off, step, cnt, ext);
}

static fortran_array<double, 2>::slice_view<1>
make_temp_desc_slice(fortran_array<double, 2>& d, int col) {
    return d.slice(all_bound{}, col);
}

int main() {
    // 1. Probe E & Probe I all 4 modes ('i', 'b', 's', 't') for arrs_section
    {
        double b[] = {1.0, 2.0, 3.0, 4.0, 5.0, 6.0};
        int off[] = {0, 0}, step[] = {1, 3}, cnt[] = {2, 2}, ext[] = {3, 2};
        arrs_section<double, 2> s(b, off, step, cnt, ext);

        // Mode 'i': immediate
        CHECK(near(((s * 2.0) + (s * 3.0)).flat_elem(2), 20.0));

        // Mode 'b': bridge (intermediate scalar chains)
        auto eb = (s * 2.0) + (s * 3.0);
        CHECK(near(eb.flat_elem(2), 20.0));

        // Mode 's': direct _ew_make on lvalue section
        auto es = _ew_make<2>(s, 2.0) + _ew_make<2>(s, 3.0);
        CHECK(near(es.flat_elem(2), 20.0));

        // Mode 't': temporary arrs_section captured in auto (must NOT dangle under ASan)
        auto et = (make_temp_sec(b) * 2.0) + (make_temp_sec(b) * 3.0);
        CHECK(near(et.flat_elem(0), 5.0));
        CHECK(near(et.flat_elem(1), 10.0));
        CHECK(near(et.flat_elem(2), 20.0));
        CHECK(near(et.flat_elem(3), 25.0));
    }

    // 2. Probe I 't' for fortran_array::slice_view::_ew_leaf_t
    {
        double b[] = {1.0, 2.0, 3.0, 4.0, 5.0, 6.0};
        std::ptrdiff_t dext[] = {2, 3}, dlb[] = {1, 1};
        auto d = fortran_array<double, 2>::from_contiguous(b, dext, dlb);

        auto et = (make_temp_desc_slice(d, 1) * 2.0)
                + (make_temp_desc_slice(d, 2) * 3.0);
        CHECK(near(et.flat_elem(0), 2.0 * 1.0 + 3.0 * 3.0));
        CHECK(near(et.flat_elem(1), 2.0 * 2.0 + 3.0 * 4.0));

        // Also test non-linear slice_view via explicit _ew_leaf_t construction
        auto sv_col3 = d.slice(range{2, 1, -1}, 3);
        auto e_rev = (sv_col3 * 1.0) + (make_temp_desc_slice(d, 3) * 0.5);
        CHECK(near(e_rev.flat_elem(0), 6.0 + 2.5));
        CHECK(near(e_rev.flat_elem(1), 5.0 + 3.0));
    }

    // 3. Probe J: mixed integer section * real/double scalar, no truncation
    {
        int raw[] = {3, 99, 5, 7, 99, 9};
        int off[] = {0, 0}, step[] = {2, 3}, cnt[] = {2, 2}, ext[] = {3, 2};
        arrs_section<int, 2> s(raw, off, step, cnt, ext);
        auto ef = s * 0.5f;
        static_assert(std::is_same_v<decltype(ef)::value_type, float>);
        CHECK(near(ef.flat_elem(0), 1.5, 1e-6));
        CHECK(near(ef.flat_elem(1), 2.5, 1e-6));
        CHECK(near(ef.flat_elem(2), 3.5, 1e-6));
        CHECK(near(ef.flat_elem(3), 4.5, 1e-6));
        arr<float, 2> z(2, 2);
        z = s * 0.5f;
        CHECK(near(z(1, 1), 1.5, 1e-6));
        CHECK(near(z(2, 2), 4.5, 1e-6));

        // Reverse scalar - sec and scalar / sec
        auto rsub = 10.0 - s;
        static_assert(std::is_same_v<decltype(rsub)::value_type, double>);
        CHECK(near(rsub.flat_elem(0), 7.0));
        CHECK(near(rsub.flat_elem(3), 1.0));

        auto rdiv = 30.0 / s;
        CHECK(near(rdiv.flat_elem(0), 10.0));
        CHECK(near(rdiv.flat_elem(1), 6.0));

        auto neg = -s;
        CHECK_EQ(neg.flat_elem(0), -3);
        CHECK_EQ(neg.flat_elem(3), -9);
    }

    // 4. Rank preservation on _ew_bin and _ew_neg via to_arr_ranked<SR>()
    {
        double raw[] = {1.0, 2.0, 3.0, 4.0, 5.0, 6.0};
        int off[] = {0, 0}, step[] = {1, 2}, cnt[] = {2, 3}, ext[] = {2, 3};
        arrs_section<double, 2> s(raw, off, step, cnt, ext);
        auto e = s + s;
        auto m = e.to_arr_ranked<2>();
        static_assert(decltype(m)::_f2c_rank == 2);
        CHECK_EQ(m.extent(0), 2);
        CHECK_EQ(m.extent(1), 3);
        CHECK(near(m(1, 1), 2.0));
        CHECK(near(m(2, 3), 12.0));

        auto en = -e;
        auto mn = en.to_arr_ranked<2>();
        CHECK_EQ(mn.extent(0), 2);
        CHECK_EQ(mn.extent(1), 3);
        CHECK(near(mn(2, 3), -12.0));

        // Rank-reducing 1D section of rank-2 parent: to_arr_ranked<1>() vs <2>()
        int step1[] = {0, 2}, cnt1[] = {1, 3};
        arrs_section<double, 2> s1(raw, off, step1, cnt1, ext);
        auto e1 = s1 * 2.0;
        auto v1 = e1.to_arr_ranked<1>();
        CHECK_EQ(v1.extent(0), 3);
        CHECK(near(v1(1), 2.0));
        CHECK(near(v1(2), 6.0));
        CHECK(near(v1(3), 10.0));
        auto v2 = e1.to_arr_ranked<2>();
        CHECK_EQ(v2.extent(0), 1);
        CHECK_EQ(v2.extent(1), 3);
        CHECK(near(v2(1, 3), 10.0));
    }

    // 5. Complex scalar * arrs_section (arithmetic and complex sections)
    // Per F2018 10.1.5.2.1 Table 10.2: c8 * r8 -> c16, c8 * r4 -> c8.
    {
        double raw[] = {1.0, 2.0, 3.0, 4.0};
        int off[] = {0, 0}, step[] = {1, 2}, cnt[] = {2, 2}, ext[] = {2, 2};
        arrs_section<double, 2> sd(raw, off, step, cnt, ext);
        f2c_c8 c8{1.0f, 2.0f};
        auto ec16_mix = c8 * sd;
        static_assert(std::is_same_v<decltype(ec16_mix)::value_type, f2c_c16>);
        CHECK(near(ec16_mix.flat_elem(0).r, 1.0, 1e-12));
        CHECK(near(ec16_mix.flat_elem(0).i, 2.0, 1e-12));
        CHECK(near(ec16_mix.flat_elem(3).r, 4.0, 1e-12));
        CHECK(near(ec16_mix.flat_elem(3).i, 8.0, 1e-12));

        float fraw[] = {1.0f, 2.0f, 3.0f, 4.0f};
        arrs_section<float, 2> sf(fraw, off, step, cnt, ext);
        auto ec8 = c8 * sf;
        static_assert(std::is_same_v<decltype(ec8)::value_type, f2c_c8>);
        CHECK(near(ec8.flat_elem(0).r, 1.0, 1e-6));
        CHECK(near(ec8.flat_elem(3).i, 8.0, 1e-6));

        f2c_c16 craw[] = {{1.0, 1.0}, {2.0, -1.0}, {0.0, 3.0}, {-1.0, 2.0}};
        arrs_section<f2c_c16, 2> sc(craw, off, step, cnt, ext);
        f2c_c16 k{2.0, 0.0};
        auto ec16 = k * sc;
        CHECK(near(ec16.flat_elem(0).r, 2.0));
        CHECK(near(ec16.flat_elem(0).i, 2.0));
        auto ec16n = -sc;
        CHECK(near(ec16n.flat_elem(1).r, -2.0));
        CHECK(near(ec16n.flat_elem(1).i, 1.0));
    }

    // 6. scalar_ptr<double> * arr / farrs / arrs_section / _ew_*
    {
        double sv = 2.5;
        scalar_ptr<double> sp(&sv);

        arr<double, 1> a(2);
        a(1) = 2.0; a(2) = 4.0;
        auto pa = sp * a;
        CHECK(near(pa(1), 5.0));
        CHECK(near(pa(2), 10.0));

        farrs<double, 2, 1> fa;
        fa(1) = 2.0; fa(2) = 4.0;
        auto pfa = fa * sp;
        CHECK(near(pfa(1), 5.0));
        CHECK(near(pfa(2), 10.0));

        double raw[] = {2.0, 4.0};
        int off[] = {0}, step[] = {1}, cnt[] = {2}, ext[] = {2};
        arrs_section<double, 1> sec(raw, off, step, cnt, ext);
        auto psec = sp * sec;
        CHECK(near(psec.flat_elem(0), 5.0));
        CHECK(near(psec.flat_elem(1), 10.0));

        auto pew = (sec * 2.0) + sp;
        CHECK(near(pew.flat_elem(0), 6.5));
        CHECK(near(pew.flat_elem(1), 10.5));
    }

    // 7. Logical && / || on slice_view and arrs_section
    {
        f2c_l4 raw[] = {f2c_l4(F2C_LOGICAL_TRUE_4), f2c_l4(0), f2c_l4(F2C_LOGICAL_TRUE_4), f2c_l4(0)};
        std::ptrdiff_t lext[] = {2, 2}, llb[] = {1, 1};
        auto d = fortran_array<f2c_l4, 2>::from_contiguous(raw, lext, llb);

        auto s1 = d.slice(all_bound{}, 1);
        auto s2 = d.slice(all_bound{}, 2);
        auto lor = s1 || s2;
        auto land = s1 && s2;
        CHECK(static_cast<bool>(lor(1)));
        CHECK(!static_cast<bool>(lor(2)));
        CHECK(static_cast<bool>(land(1)));
        CHECK(!static_cast<bool>(land(2)));

        int off[] = {0, 0}, step[] = {1, 0}, cnt[] = {2, 1}, ext[] = {2, 2};
        arrs_section<f2c_l4, 2> lsec(raw, off, step, cnt, ext);
        arr<f2c_l4, 1> la(2);
        la(1) = f2c_l4(0);
        la(2) = f2c_l4(F2C_LOGICAL_TRUE_4);
        auto lmix = lsec && la;
        CHECK(!static_cast<bool>(lmix(1)));
        CHECK(!static_cast<bool>(lmix(2)));
    }

    // 8. arr_accum_section: mixed type to_arr() & aliasing fallback & strided view
    {
        arr<int, 1> bi(3);
        bi(1) = 1; bi(2) = 2; bi(3) = 3;
        int raw[] = {3, 5, 7};
        int off[] = {0}, step[] = {1}, cnt[] = {3}, ext[] = {3};
        arrs_section<int, 1> sec(raw, off, step, cnt, ext);
        auto mixed = bi + sec * 0.5;
        static_assert(std::is_same_v<decltype(mixed)::value_type, double>);
        auto mv = mixed.to_arr();
        CHECK(near(mv(1), 2.5));
        CHECK(near(mv(2), 4.5));
        CHECK(near(mv(3), 6.5));

        // Aliasing: b = b + b(2:4) * 1.0
        double bd[] = {1.0, 2.0, 3.0, 4.0};
        arr<double, 1> bview(bd, std::array<int, 1>{3}, std::array<int, 1>{1}, 1);
        int off2[] = {1}, step2[] = {1}, cnt2[] = {3}, ext2[] = {4};
        arrs_section<double, 1> bsec(bd, off2, step2, cnt2, ext2);
        bview = bview + bsec * 1.0;
        CHECK(near(bd[0], 3.0));
        CHECK(near(bd[1], 5.0));
        CHECK(near(bd[2], 7.0));
    }

    return rt_check::done();
}
