// 复数除法不许在中间量溢出 —— 与 gfortran 的复数除法语义一致。
//
// ### 语料事实（edd 门禁 TEST 5，`zctest` 的 ZCPOSV 段 80/416 失败）
//
// `benchmarks/lapack/SRC/zcposv.f` 的单精度迭代精化失败后会退回双精度。
// `zctest` 的 `zdrvac` 用 `ZLATB4('ZPO', 9, ...)` 生成 **type 9** 矩阵，
// 其 `ANORM = LARGE = 1/SMALL` 约 4.0E+292。`ZPOTRF2`/`ZPOTRF` 内部做
// `A(1,2)/conjg(A(1,1))` 这类除法，而朴素的
// `(a.r*b.r + a.i*b.i) + i*(a.i*b.r - a.r*b.i)` 会在 `a.r*b.r` 上先溢出
// （1E291 的乘积超出 double 上限 1.8E308 的直接平方），把可表示的结果变成 Inf/NaN。
//
// 迁自 tests/unit/test_complex_division_does_not_overflow.py（4 个测试共用
// 一个探针，此处合并为一次运行）。原第 4 个测试的注释值得保留：**只查
// isfinite 会假通过** —— 分母平方溢出时结果是 0（不是 inf），所以这里对
// 分母巨大的情形断言的是**值**，不是有限性。
#include "runtime/common.h"

#include <cmath>

#include "check.h"

int main() {
    // 1. zcposv/ztrsm 的真实量级（逐位取自 zctest 的 type 9 输入）：
    //    A(1,2)/conjg(A(1,1))，A(1,1) 已被 SQRT 覆盖成纯实数。
    f2c_c16 a = {8.803850345319654E+291, -4.6809623287567215E+291};
    f2c_c16 b = {1.7419570622370545E+146, -0.0};
    f2c_c16 q = a / b;
    CHECK(std::isfinite(q.r) && std::isfinite(q.i));
    // 参考实现逐位取值。
    const double er = 5.053999628448695e145, ei = -2.687185826925803e145;
    CHECK(std::abs(q.r - er) <= 1e-15 * std::abs(er));
    CHECK(std::abs(q.i - ei) <= 1e-15 * std::abs(ei));

    // 2. 回归：常规值必须精确 —— (1+i)/(1-i) = i。
    f2c_c16 o = {1.0, 1.0}, t = {1.0, -1.0};
    f2c_c16 r2 = o / t;
    CHECK(std::abs(r2.r) < 1e-15);
    CHECK(std::abs(r2.i - 1.0) < 1e-15);

    // 3. 单精度同型：(5.2E+37,-4.6E+37)/(1.7E+37,0)。float 上限 3.4E38，
    //    中间积更容易溢出，所以修法必须同时覆盖 c8。
    f2c_c8 a8 = {5.2E+37f, -4.6E+37f};
    f2c_c8 b8 = {1.7E+37f, 0.0f};
    f2c_c8 q8 = a8 / b8;
    CHECK(std::isfinite((double)q8.r) && std::isfinite((double)q8.i));

    // 4. 分母两个分量都巨大时，分母自身的平方会先溢出：
    //    1/(1E200+1E200i) = 5E-201 - 5E-201i。**不是 0** —— 0 说明
    //    b.r*b.r + b.i*b.i 先成 inf 再 1/inf = 0。
    f2c_c16 c = {1.0, 0.0};
    f2c_c16 d = {1.0E+200, 1.0E+200};
    f2c_c16 r4 = c / d;
    CHECK(std::abs((double)r4.r - 5.0e-201) < 1e-206);
    CHECK(std::abs((double)r4.i + 5.0e-201) < 1e-206);

    // 5. 实数除复数（s / z）也必须走同一条路径。
    f2c_c16 r5 = 1.0 / d;
    CHECK(std::abs((double)r5.r - 5.0e-201) < 1e-206);

    return rt_check::done();
}
