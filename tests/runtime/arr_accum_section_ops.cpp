#include "runtime/common.h"
#include "check.h"
#include <cmath>

static bool near(double a, double b) {
    return std::fabs(a - b) < 1e-12;
}

int main() {
    // 1. Self-accumulation b = b + sec * k (fused path)
    {
        f2c::arr<double, 2> b(2, 3);
        f2c::arr<double, 3> src(2, 3, 2);
        for (int i = 1; i <= 2; ++i)
            for (int j = 1; j <= 3; ++j) {
                b(i, j) = i * 10.0 + j;
                src(i, j, 2) = i + 2.0 * j;
            }
        b = b + src(f2c::sec::all, f2c::sec::all, 2) * 0.5;
        for (int i = 1; i <= 2; ++i)
            for (int j = 1; j <= 3; ++j)
                CHECK(near(b(i, j), (i * 10.0 + j) + 0.5 * (i + 2.0 * j)));
    }

    // 2. Section assignment from arr_accum_section:
    //    v1(:, gp) = x_r - director(:, gp) * s1 / s2
    {
        f2c::arr<double, 2> v1(3, 2);
        f2c::arr<double, 1> x_r(3);
        f2c::arr<double, 2> director(3, 2);
        x_r(1) = 10.0; x_r(2) = 20.0; x_r(3) = 30.0;
        director(1, 2) = 2.0; director(2, 2) = 4.0; director(3, 2) = 6.0;
        v1(f2c::sec::all, 2) = x_r - director(f2c::sec::all, 2) * 3.0 / 2.0;
        CHECK(near(v1(1, 2), 7.0));
        CHECK(near(v1(2, 2), 14.0));
        CHECK(near(v1(3, 2), 21.0));
    }

    // 3. Multi-term weighted section sum (4+ terms)
    {
        f2c::arr<double, 2> out(1, 3);
        f2c::arr<double, 2> a(1, 3), b(1, 3), c(1, 3), d(1, 3);
        for (int j = 1; j <= 3; ++j) {
            a(1, j) = 1.0 * j;
            b(1, j) = 2.0 * j;
            c(1, j) = 3.0 * j;
            d(1, j) = 4.0 * j;
        }
        out(1, f2c::sec::all) = 2.0 * a(1, f2c::sec::all)
                              + 3.0 * b(1, f2c::sec::all)
                              + 4.0 * c(1, f2c::sec::all)
                              + 5.0 * d(1, f2c::sec::all);
        for (int j = 1; j <= 3; ++j) {
            double want = (2.0 * 1.0 + 3.0 * 2.0 + 4.0 * 3.0 + 5.0 * 4.0) * j;
            CHECK(near(out(1, j), want));
        }
    }

    // 4. Lvalue chain + const arr + sec * k
    {
        f2c::arr<double, 1> x_r(3);
        f2c::arr<double, 2> a(1, 3), b(1, 3);
        for (int j = 1; j <= 3; ++j) {
            x_r(j) = 100.0 * j;
            a(1, j) = 1.0 * j;
            b(1, j) = 2.0 * j;
        }
        f2c::arr<double, 1> res = (x_r + a(1, f2c::sec::all) * 2.0) + b(1, f2c::sec::all) * 3.0;
        const f2c::arr<double, 1>& cx = x_r;
        f2c::arr<double, 1> res_const = cx + a(1, f2c::sec::all) * 2.0;
        for (int j = 1; j <= 3; ++j) {
            CHECK(near(res(j), (100.0 + 2.0 + 6.0) * j));
            CHECK(near(res_const(j), (100.0 + 2.0) * j));
        }
    }

    return rt_check::done();
}
