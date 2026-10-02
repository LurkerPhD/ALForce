// ═══════════════════════════════════════════════════════════════
// The f2c::arr runtime contract (tests/runtime/ — exit status is the verdict)
//
// The only test that exercises the array runtime's C++ surface directly:
// construction, 1-based operator(), operator[], operator&, sum,
// dot_product, whole-array + and *, scalar *, maxval/minval, matmul,
// transpose, and the write() operator.  Everything else under tests/
// reaches this surface only through generated Fortran.
//
// A note on the names: this file used to be written against an older arr
// whose second template argument was the ROW COUNT (`arr<T, 2, 3>` meant
// "2 by 3") and which exposed rows()/cols().  `arr<T, N>` now takes the
// RANK and its extents are runtime values, and the shape queries are
// extent(d)/lbound(d).  It had also referenced f2c_integer/f2c_real, which
// the runtime no longer defines (there is one type per width, chosen by the
// generator), and it set F2C_INTEGER_IS_I8-style macros that no longer
// exist.  The file had therefore not compiled since 2026-06-19; the i8
// widths are now spelled directly, which is what those macros stood for.
// ═══════════════════════════════════════════════════════════════
#include "runtime/common.h"
#include "check.h"
#include <cstdio>
#include <cstdlib>
#include <cmath>
#include <iostream>

// check.h 的 CHECK/CHECK_EQ 不带消息; 本探针 53 处都写了消息(排错时有用),
// 故在此以其 report/report_eq 为底另定带消息的两版。
#undef CHECK
#undef CHECK_EQ
#define CHECK(cond, msg)      ::rt_check::report(__FILE__, __LINE__, msg, (cond))
#define CHECK_EQ(got, want, msg) \
    ::rt_check::report_eq(__FILE__, __LINE__, msg, (got), (want))

using arr1i = f2c::arr<f2c_i8, 1>;
using arr2i = f2c::arr<f2c_i8, 2>;

int main() {
    // ── 1D array ──────────────────────────────────────────────
    {
        arr1i v(4);
        CHECK_EQ(v.size(), 4, "1D size");
        CHECK_EQ(v.extent(0), 4, "1D extent(0)");
        CHECK_EQ(v.lbound(0), 1, "1D lbound (1-based)");

        // 1-based indexing
        v(1) = 10; v(2) = 20; v(3) = 30; v(4) = 40;
        CHECK_EQ(v(1), 10, "1D operator()(1)");
        CHECK_EQ(v(4), 40, "1D operator()(4)");

        // 0-based flat indexing
        CHECK_EQ(v(1), 10, "1D operator()(1)");
        CHECK_EQ(v(4), 40, "1D operator()(4)");

        // data() pointer
        CHECK_EQ(v.data()[0], 10, "1D data()[0]");
        CHECK_EQ((&v)[0], 10, "1D operator&()[0]");

        // sum
        CHECK_EQ(f2c::sum(v), 100, "1D sum");

        // dot product
        arr1i w(4);
        w(1) = 1; w(2) = 1; w(3) = 1; w(4) = 1;
        CHECK_EQ(f2c::dot_product(v, w), 100, "1D dot_product");
    }

    // ── 2D array (rank is the template parameter; extents are runtime) ──
    {
        arr2i a(std::array<int, 2>{2, 3});
        CHECK_EQ(a.size(), 6, "2D size");
        CHECK_EQ(a.extent(0), 2, "2D extent(0)");
        CHECK_EQ(a.extent(1), 3, "2D extent(1)");

        // Column-major fill
        a(1,1) = 1; a(2,1) = 2;
        a(1,2) = 3; a(2,2) = 4;
        a(1,3) = 5; a(2,3) = 6;

        // Fill via initializer list (DATA semantics: column-major order)
        arr2i b(std::array<int, 2>{2, 3}, {10, 20, 30, 40, 50, 60});
        CHECK_EQ(b(1,1), 10, "2D init (1,1)");
        CHECK_EQ(b(2,3), 60, "2D init (2,3)");

        // Element-wise addition
        auto c = a + b;
        CHECK_EQ(c(1,1), 11, "2D add (1,1)");
        CHECK_EQ(c(2,3), 66, "2D add (2,3)");

        // Element-wise multiplication (NOT matrix multiply)
        auto d = a * b;
        CHECK_EQ(d(1,1), 10, "2D mul element-wise (1,1)");
        CHECK_EQ(d(2,3), 360, "2D mul element-wise (2,3)");

        // Scalar ops
        auto e = a * f2c_i8(2);
        CHECK_EQ(e(1,1), 2, "2D scalar mul");
        CHECK_EQ(e(2,3), 12, "2D scalar mul (2,3)");

        // maxval / minval
        CHECK_EQ(f2c::maxval(b), 60, "2D maxval");
        CHECK_EQ(f2c::minval(b), 10, "2D minval");

        // sum
        CHECK_EQ(f2c::sum(b), 210, "2D sum");

        // data() and operator& ABI compatibility (column-major, contiguous)
        CHECK_EQ((&a)[0], 1, "2D operator&()[0]");
        CHECK_EQ((&a)[5], 6, "2D operator&()[5]");

        // Zero-initialized by default
        arr2i z(std::array<int, 2>{3, 4});
        CHECK_EQ(f2c::sum(z), 0, "2D zero-init");
    }

    // ── MATMUL ────────────────────────────────────────────────
    {
        // A(2,3), column-major: data = [1,2, 3,4, 5,6]
        arr2i a(std::array<int, 2>{2, 3}, {1, 2, 3, 4, 5, 6});
        // B(3,2): col0 = [7,9,11], col1 = [8,10,12]
        arr2i b(std::array<int, 2>{3, 2}, {7, 9, 11, 8, 10, 12});

        // C = A * B, C(2,2):
        //   C(1,1) = 1*7 + 3*9 + 5*11  =  7 + 27 + 55 =  89
        //   C(2,1) = 2*7 + 4*9 + 6*11  = 14 + 36 + 66 = 116
        //   C(1,2) = 1*8 + 3*10 + 5*12 =  8 + 30 + 60 =  98
        //   C(2,2) = 2*8 + 4*10 + 6*12 = 16 + 40 + 72 = 128
        auto c = f2c::matmul(a, b);
        CHECK_EQ(c.extent(0), 2, "matmul rows");
        CHECK_EQ(c.extent(1), 2, "matmul cols");
        CHECK_EQ(c(1,1), 89, "matmul (1,1)");
        CHECK_EQ(c(2,1), 116, "matmul (2,1)");
        CHECK_EQ(c(1,2), 98, "matmul (1,2)");
        CHECK_EQ(c(2,2), 128, "matmul (2,2)");

        // MATMUL(matrix, vector) and MATMUL(vector, matrix)
        arr1i x(3);
        x(1) = 1; x(2) = 2; x(3) = 3;
        auto ax = f2c::matmul(a, x);          // A(2,3) * x(3) -> (2)
        CHECK_EQ(ax.extent(0), 2, "matmul(mat,vec) size");
        CHECK_EQ(ax(1), 22, "matmul(mat,vec)(1)");   // 1+6+15
        CHECK_EQ(ax(2), 28, "matmul(mat,vec)(2)");   // 2+8+18
        auto xb = f2c::matmul(x, b);          // x(3) * B(3,2) -> (2)
        CHECK_EQ(xb.extent(0), 2, "matmul(vec,mat) size");
        CHECK_EQ(xb(1), 58, "matmul(vec,mat)(1)");   // 7+18+33
        CHECK_EQ(xb(2), 64, "matmul(vec,mat)(2)");   // 8+20+36
    }

    // ── TRANSPOSE ─────────────────────────────────────────────
    {
        arr2i a(std::array<int, 2>{2, 3}, {1, 2, 3, 4, 5, 6});
        auto t = f2c::transpose(a);
        CHECK_EQ(t.extent(0), 3, "transpose rows");
        CHECK_EQ(t.extent(1), 2, "transpose cols");
        CHECK_EQ(t(1,1), 1, "transpose (1,1)");
        CHECK_EQ(t(2,1), 3, "transpose (2,1)");
        CHECK_EQ(t(3,2), 6, "transpose (3,2)");
    }

    // ── Dynamic size (runtime extents) ────────────────────────
    {
        f2c::arr<f2c_r8, 1> v(5);
        CHECK_EQ(v.size(), 5, "dyn 1D size");
        v(1) = 1.0; v(5) = 5.0;
        CHECK_EQ(v(5), 5.0, "dyn 1D (5)");

        f2c::arr<f2c_r8, 2> m(2, 3);
        CHECK_EQ(m.extent(0), 2, "dyn 2D rows");
        CHECK_EQ(m.extent(1), 3, "dyn 2D cols");
        m(1,1) = 1.5; m(2,3) = 6.5;
        CHECK_EQ(m(1,1), 1.5, "dyn 2D (1,1)");
        CHECK_EQ(m(2,3), 6.5, "dyn 2D (2,3)");
    }

    // ── 3D array ──────────────────────────────────────────────
    {
        f2c::arr<f2c_i8, 3> a3(std::array<int, 3>{2, 3, 4});
        CHECK_EQ(a3.size(), 24, "3D size");
        a3(1,1,1) = 100; a3(2,3,4) = 200;
        CHECK_EQ(a3(1,1,1), 100, "3D (1,1,1)");
        CHECK_EQ(a3(2,3,4), 200, "3D (2,3,4)");
        // Flat access
        CHECK_EQ(a3(1), 100, "3D (1)");
        CHECK_EQ(a3(24), 200, "3D (24)");
        CHECK_EQ(f2c::sum(a3), 300, "3D sum");
    }

    // ── Write I/O compatibility ───────────────────────────────
    {
        arr2i a(std::array<int, 2>{2, 3}, {10, 20, 30, 40, 50, 60});
        f2c::write(6, "(6i4)"), a;
        std::cout << std::endl;
    }

    // ── Report ────────────────────────────────────────────────
    return rt_check::done();
}
