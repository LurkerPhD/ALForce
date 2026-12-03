#include "runtime/common.h"
#include "check.h"
#include <cmath>

static bool near(double a, double b) { return std::fabs(a - b) < 1e-12; }

int main() {
    // A rank-2 descriptor array whose ROWS are the rank-1 sections (strided).
    f2c::fortran_array<double, 2> xel;
    xel.resize(8, 3);
    for (int i = 1; i <= 8; ++i)
        for (int j = 1; j <= 3; ++j) xel(i, j) = i * 10.0 + j;

    double gbuf[9] = {0};
    f2c::array<double, 2, f2c::ext<3, 3, 1, 1>> g(gbuf);
    f2c::array<double, 2, f2c::ext<3, 8, 1, 1>, f2c::own> dir;
    for (int i = 1; i <= 3; ++i)
        for (int j = 1; j <= 8; ++j) dir(i, j) = i * 0.1 + j * 0.01;

    // 1. The MITC_COVARIANT_BASIS statement: section + descriptor row * s + section chain.
    const double a = 0.5, b = 0.25, c = 3.0;
    g(f2c::sec::all, 1) = g(f2c::sec::all, 1) + xel(2, f2c::sec::all) * a
                          + dir(f2c::sec::all, 2) * b / 2.0 * c;
    for (int i = 1; i <= 3; ++i)
        CHECK(near(g(i, 1), xel(2, i) * a + dir(i, 2) * b / 2.0 * c));

    // 2. Descriptor row minus descriptor row, materialized for a call.
    auto tmp = f2c::value_of(xel(3, f2c::sec::all) - xel(1, f2c::sec::all));
    const double* p = static_cast<const double*>(f2c_arg(tmp));
    for (int i = 1; i <= 3; ++i) CHECK(near(p[i - 1], xel(3, i) - xel(1, i)));

    // 3. Negation and scalar-first forms.
    auto neg = f2c::value_of(-xel(2, f2c::sec::all));
    auto sc = f2c::value_of(2.0 * xel(2, f2c::sec::all));
    for (int i = 1; i <= 3; ++i) {
        CHECK(near(neg(i), -xel(2, i)));
        CHECK(near(sc(i), 2.0 * xel(2, i)));
    }
    return rt_check::done();
}
