// 复数数组表达式：`conjg(区段)` 与 `复数标量 × 复数数组`——三条能力都要**算出值**。
//
// 语料事实（eddJ baseline，`SRC/claqz2.cpp:185`，源码 `claqz2.f`）：
//
//     A( KWTOP:KWBOT, KWTOP-1 ) = A( KWTOP, KWTOP-1 ) *CONJG( QC( 1, 1:JW-ND ) )
//
// **一条表达式里叠了三层**，每一层单独都要修，而后一层被前一层掩盖
// （第一层报错时看不到第二层）：
//
//   1. `f2c::conjg` 只有标量重载 ——
//      `error: no matching function for call to 'conjg(f2c::arr<f2c_c8, 1>)'`
//   2. `operator*(S, arr)` 的 `enable_if` 是 `std::is_arithmetic_v<S>`，把
//      **COMPLEX 标量**挡掉了 ——
//      `error: no match for 'operator*' (operand types are 'f2c_c8' and ...)`
//   3. `operator*(arr, S)` 同一个 `enable_if` —— 它在第 2 层放行之后才露出来。
//
// 原测试只做 `-fsyntax-only`：「能编译」被当成通过。但 `conjg` 的数组重载若把
// 实部/虚部弄反、或 `s * a` 落到错误的元素，编译一样通过。此处**跑起来断言值**。
//
// 迁自 tests/unit/test_complex_array_expression.py 的第 2 个测试
// （test_the_runtime_supports_complex_array_expressions），并把断言从
// 「编过」升级为「值对」。
#include "runtime/common.h"

#include "check.h"

int main() {
    // a = [1+2i, 3-4i, -1+0.5i]
    f2c::arr<f2c_c8, 1> a(3);
    a(1) = f2c_c8(1.0f, 2.0f);
    a(2) = f2c_c8(3.0f, -4.0f);
    a(3) = f2c_c8(-1.0f, 0.5f);

    // 1. conjg 的**数组**重载：逐元素取共轭。
    {
        auto x = f2c::conjg(a);
        CHECK_EQ((double)x(1).r, 1.0);
        CHECK_EQ((double)x(1).i, -2.0);
        CHECK_EQ((double)x(2).r, 3.0);
        CHECK_EQ((double)x(2).i, 4.0);
        CHECK_EQ((double)x(3).r, -1.0);
        CHECK_EQ((double)x(3).i, -0.5);
    }

    // 2. 复数标量在**左**：s * a。语料那条就是 `A(..) * CONJG(QC(..))`，
    //    左边是复数标量，右边是数组。
    {
        f2c_c8 s(1.0f, 1.0f);
        auto y = s * a;
        // (1+i)(1+2i) = 1 + 2i + i + 2i^2 = -1 + 3i
        CHECK_EQ((double)y(1).r, -1.0);
        CHECK_EQ((double)y(1).i, 3.0);
        // (1+i)(3-4i) = 3 - 4i + 3i - 4i^2 = 7 - i
        CHECK_EQ((double)y(2).r, 7.0);
        CHECK_EQ((double)y(2).i, -1.0);
    }

    // 3. 复数标量在**右**：a * s。第 3 层，只有前两层放行后才露出来。
    {
        f2c_c8 s(1.0f, 1.0f);
        auto z = a * s;
        CHECK_EQ((double)z(1).r, -1.0);   // 乘法可交换，与 y 同值
        CHECK_EQ((double)z(1).i, 3.0);
        CHECK_EQ((double)z(2).r, 7.0);
        CHECK_EQ((double)z(2).i, -1.0);
    }

    // 反向红线：实数标量的两条路径不许被复数重载带坏。
    {
        auto p = 2.0f * a;
        CHECK_EQ((double)p(1).r, 2.0);
        CHECK_EQ((double)p(1).i, 4.0);
        auto q = a * 2.0f;
        CHECK_EQ((double)q(2).r, 6.0);
        CHECK_EQ((double)q(2).i, -8.0);
    }

    return rt_check::done();
}
