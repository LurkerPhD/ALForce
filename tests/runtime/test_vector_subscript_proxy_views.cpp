// Runtime contract test for vector_subscript_proxy / vector_subscript_ref /
// vector_subscript_at / array_traits<vector_subscript_proxy> on proxy-returning
// views (farrs_view, dyn_view, alias_view whose operator() returns common_ref<T>).
// Covers 1D & 2D read/write, scalar/array/common_ref assignment, const reads,
// and array_traits flat_elem/flat_elem_mut (OpenFAST SeaState_Output.cpp:448).
#include <cassert>
#include <cmath>
#include <cstdio>
#include "runtime/common.h"

int main() {
    // 1. 1D farrs_view with 0-based lower bound (exact SeaState_Output.cpp:448)
    {
        f2c_r8 buf[10] = {0};
        f2c::farrs_view<f2c_r8, 10, 0> allouts(buf);
        f2c::arr<f2c_i4, 1> idx{1, 5, 9};
        f2c::arr<f2c_r8, 1> rhs{1.5, 2.5, 3.5};

        f2c::vector_subscript_ref(allouts, idx) = rhs;
        assert(buf[1] == 1.5 && buf[5] == 2.5 && buf[9] == 3.5);
        assert(buf[0] == 0.0 && buf[2] == 0.0);

        const auto proxy = f2c::vector_subscript_ref(allouts, idx);
        assert(static_cast<f2c_r8>(proxy(1)) == 1.5);
        assert(static_cast<f2c_r8>(proxy(2)) == 2.5);
        assert(static_cast<f2c_r8>(proxy.flat_elem(2)) == 3.5);
        assert(static_cast<f2c_r8>(f2c::vector_subscript_at(allouts, 2, idx)) == 2.5);

        using Traits = f2c::array_traits<decltype(f2c::vector_subscript_ref(allouts, idx))>;
        auto mproxy = f2c::vector_subscript_ref(allouts, idx);
        assert(static_cast<f2c_r8>(Traits::flat_elem(mproxy, 0)) == 1.5);
        Traits::flat_elem_mut(mproxy, 1) = 9.25;
        assert(buf[5] == 9.25);

        // Scalar assign + common_ref scalar assign
        f2c::vector_subscript_ref(allouts, idx) = 4.0;
        assert(buf[1] == 4.0 && buf[5] == 4.0 && buf[9] == 4.0);
        f2c_r8 raw_s = 7.5;
        f2c::common_ref<f2c_r8> cr_s(&raw_s);
        f2c::vector_subscript_ref(allouts, idx) = cr_s;
        assert(buf[1] == 7.5 && buf[5] == 7.5 && buf[9] == 7.5);
    }

    // 2. 2D farrs_view vector subscript read & write (mixed scalar + vector & 2D vector)
    {
        f2c_r8 mat_buf[12] = {0};
        f2c::farrs_view<f2c_r8, 3, 4, 1, 1> mat(mat_buf);
        f2c::arr<f2c_i4, 1> rows{3, 1};
        f2c::arr<f2c_i4, 1> cols{4, 2};
        f2c::arr<f2c_r8, 2> vals(std::array<int, 2>{2, 2}, {11.0, 22.0, 33.0, 44.0});

        f2c::vector_subscript_ref(mat, rows, cols) = vals;
        assert(static_cast<f2c_r8>(mat(3, 4)) == 11.0);
        assert(static_cast<f2c_r8>(mat(1, 4)) == 22.0);
        assert(static_cast<f2c_r8>(mat(3, 2)) == 33.0);
        assert(static_cast<f2c_r8>(mat(1, 2)) == 44.0);

        auto gathered = f2c::vector_subscript(mat, rows, cols);
        assert(gathered(1, 1) == 11.0 && gathered(2, 1) == 22.0);
        assert(gathered(1, 2) == 33.0 && gathered(2, 2) == 44.0);

        f2c::vector_subscript_ref(mat, 2, cols) = -1.5;
        assert(static_cast<f2c_r8>(mat(2, 4)) == -1.5);
        assert(static_cast<f2c_r8>(mat(2, 2)) == -1.5);
    }

    // 3. 1D & 2D alias_view (COMMON / EQUIVALENCE) & dyn_view
    {
        f2c_r8 abuf[6] = {10, 20, 30, 40, 50, 60};
        f2c::alias_view<f2c_r8, 1> av(abuf, std::array<int, 1>{6});
        f2c::arr<f2c_i4, 1> idx{6, 2, 4};
        f2c::arr<f2c_r8, 1> nv{1.0, 2.0, 3.0};

        f2c::vector_subscript_ref(av, idx) = nv;
        assert(abuf[5] == 1.0 && abuf[1] == 2.0 && abuf[3] == 3.0);
        assert(abuf[0] == 10.0 && abuf[2] == 30.0);

        auto dv = f2c::view<f2c_r8>(abuf, 2, 3);
        f2c::arr<f2c_i4, 1> cidx{3, 1};
        f2c::vector_subscript_ref(dv, 2, cidx) = f2c::arr<f2c_r8, 1>{99.0, 88.0};
        assert(static_cast<f2c_r8>(dv(2, 3)) == 99.0);
        assert(static_cast<f2c_r8>(dv(2, 1)) == 88.0);
    }

    // 4. Cross-type common_ref scalar assign into complex farrs_view vector subscript
    {
        f2c_c16 cbuf[4] = {f2c_c16{1, 1}, f2c_c16{2, 2}, f2c_c16{3, 3}, f2c_c16{4, 4}};
        f2c::farrs_view<f2c_c16, 4, 1> cv(cbuf);
        f2c::arr<f2c_i4, 1> idx{4, 2};
        f2c_r8 s_raw = 5.5;
        f2c::common_ref<f2c_r8> cr(&s_raw);
        f2c::vector_subscript_ref(cv, idx) = cr;
        assert(cbuf[3].r == 5.5 && cbuf[3].i == 0.0);
        assert(cbuf[1].r == 5.5 && cbuf[1].i == 0.0);
        assert(cbuf[0].r == 1.0 && cbuf[0].i == 1.0);
    }

    std::puts("PASS");
    return 0;
}
