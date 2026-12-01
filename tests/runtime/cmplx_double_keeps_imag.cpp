#include "runtime/common.h"
#include "check.h"

int main() {
    // 1. Single complex operand preserves imaginary part (c8 and c16)
    {
        f2c_c8 c8(1.5f, -2.5f);
        f2c_c16 d1 = f2c::cmplx_double(c8);
        f2c_c16 d2 = f2c::dcmplx(c8);
        CHECK_EQ(d1.r, 1.5);
        CHECK_EQ(d1.i, -2.5);
        CHECK_EQ(d2.r, 1.5);
        CHECK_EQ(d2.i, -2.5);
    }
    {
        f2c_c16 c16(3.0, -4.25);
        f2c_c16 d1 = f2c::cmplx_double(c16);
        f2c_c16 d2 = f2c::dcmplx(c16);
        CHECK_EQ(d1.r, 3.0);
        CHECK_EQ(d1.i, -4.25);
        CHECK_EQ(d2.r, 3.0);
        CHECK_EQ(d2.i, -4.25);
    }

    // 2. Real/int overloads remain unambiguous
    {
        f2c_c16 a = f2c::cmplx_double(2.0, 3.0);
        f2c_c16 b = f2c::cmplx_double(4.0);
        f2c_c16 c = f2c::cmplx_double(5.0f);
        f2c_c16 d = f2c::cmplx_double(6);
        CHECK_EQ(a.r, 2.0); CHECK_EQ(a.i, 3.0);
        CHECK_EQ(b.r, 4.0); CHECK_EQ(b.i, 0.0);
        CHECK_EQ(c.r, 5.0); CHECK_EQ(c.i, 0.0);
        CHECK_EQ(d.r, 6.0); CHECK_EQ(d.i, 0.0);

        f2c_c16 e = f2c::dcmplx(2.0, 3.0);
        f2c_c16 f = f2c::dcmplx(4.0);
        f2c_c16 g = f2c::dcmplx(5.0f);
        f2c_c16 h = f2c::dcmplx(6);
        CHECK_EQ(e.r, 2.0); CHECK_EQ(e.i, 3.0);
        CHECK_EQ(f.r, 4.0); CHECK_EQ(f.i, 0.0);
        CHECK_EQ(g.r, 5.0); CHECK_EQ(g.i, 0.0);
        CHECK_EQ(h.r, 6.0); CHECK_EQ(h.i, 0.0);
    }

    return rt_check::done();
}
