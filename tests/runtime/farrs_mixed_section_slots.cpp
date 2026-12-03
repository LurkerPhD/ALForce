#include "runtime/common.h"
#include "check.h"
#include <cmath>

static bool near(double a, double b) {
    return std::fabs(a - b) < 1e-12;
}

int main() {
    // 1. farrs<double, 6, 3, 1, 1>: mixed braced + open-tag section read and write
    {
        f2c::farrs<double, 6, 3, 1, 1> a;
        f2c::farrs<double, 6, 3, 1, 1> b;
        for (int j = 1; j <= 3; ++j) {
            for (int i = 1; i <= 6; ++i) {
                a(i, j) = i * 10.0 + j;
                b(i, j) = 0.0;
            }
        }
        b({4, 6}, f2c::sec::all) = a({4, 6}, f2c::sec::all);
        for (int j = 1; j <= 3; ++j) {
            for (int i = 1; i <= 3; ++i) CHECK(near(b(i, j), 0.0));
            for (int i = 4; i <= 6; ++i) CHECK(near(b(i, j), i * 10.0 + j));
        }

        b(f2c::sec::all, {2, 3}) = a(f2c::sec::all, {2, 3}) * 2.0;
        for (int i = 1; i <= 6; ++i) {
            CHECK(near(b(i, 2), (i * 10.0 + 2) * 2.0));
            CHECK(near(b(i, 3), (i * 10.0 + 3) * 2.0));
        }
    }

    // 2. farrs_view<double, 6, 3, 1, 1>: mixed braced + open-tag, upto/from, bare open-tag
    {
        double raw_a[18] = {};
        double raw_b[18] = {};
        f2c::farrs_view<double, 6, 3, 1, 1> va(raw_a);
        f2c::farrs_view<double, 6, 3, 1, 1> vb(raw_b);
        for (int j = 1; j <= 3; ++j) {
            for (int i = 1; i <= 6; ++i) {
                va(i, j) = i * 100.0 + j;
                vb(i, j) = -1.0;
            }
        }

        vb({4, 6}, f2c::sec::all) = va({4, 6}, f2c::sec::all);
        for (int j = 1; j <= 3; ++j) {
            for (int i = 4; i <= 6; ++i) CHECK(near(vb(i, j), i * 100.0 + j));
        }

        vb({1, 3}, f2c::sec::from(2)) = va({1, 3}, f2c::sec::from(2));
        for (int j = 2; j <= 3; ++j) {
            for (int i = 1; i <= 3; ++i) CHECK(near(vb(i, j), i * 100.0 + j));
        }
        for (int i = 1; i <= 3; ++i) CHECK(near(vb(i, 1), -1.0));

        vb(f2c::sec::upto(2), {1, 2}) = 7.5;
        CHECK(near(vb(1, 1), 7.5));
        CHECK(near(vb(2, 2), 7.5));
        CHECK(near(vb(3, 2), 302.0));

        // Bare open-tag on farrs_view
        vb(f2c::sec::all, 1) = 42.0;
        for (int i = 1; i <= 6; ++i) CHECK(near(vb(i, 1), 42.0));
    }

    // 3. 3D farrs and farrs_view mixed braced + open-tag + scalar
    {
        f2c::farrs<double, 4, 3, 2, 1, 1, 1> a3;
        double raw3[24] = {};
        f2c::farrs_view<double, 4, 3, 2, 1, 1, 1> v3(raw3);
        for (int k = 1; k <= 2; ++k)
            for (int j = 1; j <= 3; ++j)
                for (int i = 1; i <= 4; ++i)
                    a3(i, j, k) = i + 10.0 * j + 100.0 * k;

        v3(f2c::sec::all, {2, 3}, 2) = a3(f2c::sec::all, {2, 3}, 2);
        for (int i = 1; i <= 4; ++i) {
            CHECK(near(v3(i, 1, 2), 0.0));
            CHECK(near(v3(i, 2, 2), i + 220.0));
            CHECK(near(v3(i, 3, 2), i + 230.0));
        }

        a3({1, 2}, 1, f2c::sec::all) = 9.0;
        CHECK(near(a3(1, 1, 1), 9.0));
        CHECK(near(a3(2, 1, 2), 9.0));
        CHECK(near(a3(3, 1, 1), 113.0));
    }

    // 4. 1D farrs_view stepped slice
    {
        double raw1[6] = {10.0, 20.0, 30.0, 40.0, 50.0, 60.0};
        double dst1[3] = {};
        f2c::farrs_view<double, 6, 1> v1(raw1);
        f2c::farrs_view<double, 3, 1> d1(dst1);
        d1({1, 3}) = v1({6, 2, -2});
        CHECK(near(d1(1), 60.0));
        CHECK(near(d1(2), 40.0));
        CHECK(near(d1(3), 20.0));
    }

    return rt_check::done();
}
