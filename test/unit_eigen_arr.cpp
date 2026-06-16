// ═══════════════════════════════════════════════════════════════
// Unit test: f2c::arr unified eigen-backed array type
// ═══════════════════════════════════════════════════════════════
#define F2C_INTEGER_IS_I8
#define F2C_REAL_IS_DOUBLE
#define F2C_COMPILER_IFORT
#include "runtime/common.h"
#include <cstdio>
#include <cassert>
#include <cmath>
#include <iostream>

static int tests = 0, passed = 0;

#define CHECK(cond, msg) do { \
    tests++; \
    if (!(cond)) { std::cerr << "FAIL: " << msg << std::endl; } \
    else { passed++; } \
} while(0)

#define CHECK_EQ(a, b, msg) CHECK((a) == (b), msg)

int main() {
    // ── 1D array ──────────────────────────────────────────────
    {
        f2c::arr<f2c_integer, 4> v;
        CHECK_EQ(v.size(), 4, "1D size");
        CHECK_EQ(v.rows(), 4, "1D rows");
        CHECK_EQ(v.cols(), 1, "1D cols");

        // 1-based indexing
        v(1) = 10; v(2) = 20; v(3) = 30; v(4) = 40;
        CHECK_EQ(v(1), 10, "1D operator()(1)");
        CHECK_EQ(v(4), 40, "1D operator()(4)");

        // 0-based flat indexing
        CHECK_EQ(v[0], 10, "1D operator[](0)");
        CHECK_EQ(v[3], 40, "1D operator[](3)");

        // data() pointer
        CHECK_EQ(v.data()[0], 10, "1D data()[0]");
        CHECK_EQ((&v)[0], 10, "1D operator&()[0]");

        // sum
        CHECK_EQ(f2c::sum(v), 100, "1D sum");

        // dot product
        f2c::arr<f2c_integer, 4> w;
        w(1) = 1; w(2) = 1; w(3) = 1; w(4) = 1;
        CHECK_EQ(f2c::dot_product(v, w), 100, "1D dot_product");
    }

    // ── 2D array (compile-time) ───────────────────────────────
    {
        f2c::arr<f2c_integer, 2, 3> a;
        CHECK_EQ(a.size(), 6, "2D size");
        CHECK_EQ(a.rows(), 2, "2D rows");
        CHECK_EQ(a.cols(), 3, "2D cols");

        // Column-major fill
        a(1,1) = 1; a(2,1) = 2;
        a(1,2) = 3; a(2,2) = 4;
        a(1,3) = 5; a(2,3) = 6;

        // Fill via initializer list
        f2c::arr<f2c_integer, 2, 3> b = {10, 20, 30, 40, 50, 60};

        // Element-wise addition
        auto c = a + b;
        CHECK_EQ(c(1,1), 11, "2D add (1,1)");
        CHECK_EQ(c(2,3), 66, "2D add (2,3)");

        // Element-wise multiplication (NOT matrix multiply)
        auto d = a * b;
        CHECK_EQ(d(1,1), 10, "2D mul element-wise (1,1)");
        CHECK_EQ(d(2,3), 360, "2D mul element-wise (2,3)");

        // Scalar ops
        auto e = a * f2c_integer(2);
        CHECK_EQ(e(1,1), 2, "2D scalar mul");
        CHECK_EQ(e(2,3), 12, "2D scalar mul (2,3)");

        // maxval / minval
        CHECK_EQ(f2c::maxval(b), 60, "2D maxval");
        CHECK_EQ(f2c::minval(b), 10, "2D minval");

        // sum
        CHECK_EQ(f2c::sum(b), 210, "2D sum");

        // data() and operator& ABI compatibility
        CHECK_EQ((&a)[0], 1, "2D operator&()[0]");
        CHECK_EQ((&a)[5], 6, "2D operator&()[5]");

        // Zero-initialized by default
        f2c::arr<f2c_integer, 3, 4> z;
        CHECK_EQ(f2c::sum(z), 0, "2D zero-init");
    }

    // ── MATMUL ────────────────────────────────────────────────
    {
        // A(2,3)
        f2c::arr<f2c_integer, 2, 3> a = {1, 2, 3, 4, 5, 6};
        // B(3,2)
        f2c::arr<f2c_integer, 3, 2> b = {7, 9, 11, 8, 10, 12};

        // C = A * B → C(2,2)
        // Column-major storage:
        // A = [1 3 5; 2 4 6]  B = [7 11; 9 8; 10 12]
        // C(1,1) = 1*7 + 3*9 + 5*10 = 7 + 27 + 50 = 84  ? No...
        // Actually wait, Eigen's default is column-major.
        // arr<T,R,C> wraps Matrix<T,R,C,ColMajor>
        // arr<T,2,3> = Matrix<T,2,3,ColMajor>: 2 rows, 3 cols
        // a(1,1)=1, a(2,1)=2  → col 0: [1,2]  → row 1 col 1 = 1
        // a(1,2)=3, a(2,2)=4  → col 1: [3,4]
        // a(1,3)=5, a(2,3)=6  → col 2: [5,6]
        // So A = [1 3 5; 2 4 6] (2x3 matrix in row-major notation)
        //
        // Eigen treats it as Matrix<int,2,3,ColMajor> which stores:
        // data = [1, 2, 3, 4, 5, 6]
        // This is: col0=[1,2], col1=[3,4], col2=[5,6]
        // So A = [1 3 5; 2 4 6] in row-major notation
        //
        // B is arr<int,3,2>. Initializer list maps column-major:
        // b(1,1)=7, b(2,1)=9, b(3,1)=11 → col 0: [7,9,11]
        // b(1,2)=8, b(2,2)=10, b(3,2)=12 → col 1: [8,10,12]
        // B = [7 8; 9 10; 11 12] in row-major notation
        //
        // C = A * B:
        // C(1,1) = 1*7 + 3*9 + 5*11 = 7 + 27 + 55 = 89
        // C(2,1) = 2*7 + 4*9 + 6*11 = 14 + 36 + 66 = 116
        // C(1,2) = 1*8 + 3*10 + 5*12 = 8 + 30 + 60 = 98
        // C(2,2) = 2*8 + 4*10 + 6*12 = 16 + 40 + 72 = 128

        auto c = f2c::matmul(a, b);
        CHECK_EQ(c.rows(), 2, "matmul rows");
        CHECK_EQ(c.cols(), 2, "matmul cols");
        CHECK_EQ(c(1,1), 89, "matmul (1,1)");
        CHECK_EQ(c(2,1), 116, "matmul (2,1)");
        CHECK_EQ(c(1,2), 98, "matmul (1,2)");
        CHECK_EQ(c(2,2), 128, "matmul (2,2)");
    }

    // ── TRANSPOSE ─────────────────────────────────────────────
    {
        f2c::arr<f2c_integer, 2, 3> a = {1, 2, 3, 4, 5, 6};
        auto t = f2c::transpose(a);
        CHECK_EQ(t.rows(), 3, "transpose rows");
        CHECK_EQ(t.cols(), 2, "transpose cols");
        CHECK_EQ(t(1,1), 1, "transpose (1,1)");
        CHECK_EQ(t(2,1), 3, "transpose (2,1)");
        CHECK_EQ(t(3,2), 6, "transpose (3,2)");
    }

    // ── Dynamic size ──────────────────────────────────────────
    {
        f2c::arr<f2c_real> v(5);  // dynamic 1D, size 5
        CHECK_EQ(v.size(), 5, "dyn 1D size");
        v(1) = 1.0; v(5) = 5.0;
        CHECK_EQ(v(5), 5.0, "dyn 1D (5)");

        f2c::arr<f2c_real, Eigen::Dynamic, Eigen::Dynamic> m(2, 3);
        CHECK_EQ(m.rows(), 2, "dyn 2D rows");
        CHECK_EQ(m.cols(), 3, "dyn 2D cols");
        m(1,1) = 1.5; m(2,3) = 6.5;
        CHECK_EQ(m(1,1), 1.5, "dyn 2D (1,1)");
        CHECK_EQ(m(2,3), 6.5, "dyn 2D (2,3)");
    }

    // ── 3D array ──────────────────────────────────────────────
    {
        f2c::farr3d<f2c_integer, 2, 3, 4> a3;
        CHECK_EQ(a3.size(), 24, "3D size");
        a3(1,1,1) = 100; a3(2,3,4) = 200;
        CHECK_EQ(a3(1,1,1), 100, "3D (1,1,1)");
        CHECK_EQ(a3(2,3,4), 200, "3D (2,3,4)");
        // Flat access
        CHECK_EQ(a3[0], 100, "3D [0]");
        CHECK_EQ(a3[23], 200, "3D [23]");
        CHECK_EQ(f2c::sum(a3), 300, "3D sum");
    }

    // ── Write I/O compatibility ───────────────────────────────
    {
        f2c::arr<f2c_integer, 2, 3> a = {10, 20, 30, 40, 50, 60};
        f2c::write(6, "(6i4)"), a;
        std::cout << std::endl;
    }

    // ── Report ────────────────────────────────────────────────
    std::cout << "\n===== " << passed << "/" << tests << " tests passed =====" << std::endl;
    return (passed == tests) ? 0 : 1;
}
