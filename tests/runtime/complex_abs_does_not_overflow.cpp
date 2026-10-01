// `f2c::abs(complex)` 必须用 hypot 语义 —— 单分量巨大时不许中间溢出成 inf。
//
// 语料事实（edd 门禁 TEST 5：`cgees` 的 ANRM 路径）：
//
// `cgees` 先算矩阵范数再回缩。`abs` 若在 (1.01412048E31, 0) 上溢成 inf，
// `CLASCL` 会取 `mul = cto/inf = 0` 把整个矩阵清零，回缩时 `0 * inf = NaN`，
// 最终 W 与 H 对角线不一致、特征值全错。
//
// Fortran 的 ABS(complex) 用 hypot，不会中间溢出 —— `sqrt(re*re + im*im)`
// 会，因为 `re*re` 先溢出。
//
// 迁自 tests/unit/test_complex_abs_does_not_overflow.py（3 个测试共用一个
// 探针，此处合并为一次运行 —— 它们只断言同一个探针的不同输出）。
#include "runtime/common.h"

#include <cmath>

#include "check.h"

int main() {
    // 1. 单分量巨大 —— c8 / c16。gfortran 给 1.01412048E31，不是 inf。
    f2c_c8 z8 = {1.01412048E31f, 0.0f};
    f2c_c16 z16 = {1.0E300, 0.0};
    const double a8 = (double)f2c::abs(z8);
    const double a16 = f2c::abs(z16);

    CHECK(std::isfinite(a8));
    CHECK(std::abs(a8 - 1.01412048e31) <= 1e24);
    CHECK(std::isfinite(a16));
    CHECK(std::abs(a16 - 1.0e300) <= 1e288);

    // 2. 回归：常规值必须仍然精确（修法不能把普通情形改坏）。
    f2c_c8 z34 = {3.0f, 4.0f};
    CHECK(std::abs((double)f2c::abs(z34) - 5.0) < 1e-5);

    // 3. 红线：两个分量同时巨大 (1e30, 1e30) -> 1.41421351E30，不是 inf。
    f2c_c8 zbig = {1.0E30f, 1.0E30f};
    const double abig = (double)f2c::abs(zbig);
    CHECK(std::isfinite(abig));
    CHECK(std::abs(abig - 1.41421351e30) <= 1e24);

    return rt_check::done();
}
