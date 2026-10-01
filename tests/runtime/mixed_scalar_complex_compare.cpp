// 标量与 COMPLEX 比较：两个方向都必须可用，且语义正确。
//
// 语料事实（eddK baseline，`SRC/clahqr.cpp:145`，源码 `clahqr.f:345`）：
//
//     COMPLEX            ZERO, ONE          ! 行 210
//     PARAMETER          ( ZERO = ( 0.0e0, 0.0e0 ), ... )
//     REAL               RZERO, RONE, HALF  ! 行 213
//     ...
//     TST = CABS1( H( K-1, K-1 ) ) + CABS1( H( K, K ) )   ! 行 344，TST 是 REAL
//     IF( TST.EQ.ZERO ) THEN                              ! 行 345
//
//     clahqr.cpp:145:21: error: ambiguous overload for 'operator=='
//       (operand types are 'f2c_r4' {aka 'float'} and 'f2c_c8')
//
// Fortran 规定 `REAL == COMPLEX` 合法（F2018 10.1.5.2.2：数值类型按表提升，
// REAL 提升为虚部为零的 COMPLEX），所以**缺的是运行期能力，不是 lowering 缺席**。
//
// **根因是不对称**：`common.h` 的算术运算符**有**「标量在左」的镜像，
// **比较运算符没有** —— 所有混合比较都是「复在左」：
//
//     operator==(f2c_c8, f2c_r4)   ✓      operator==(f2c_r4, f2c_c8)   ✗
//     operator==(f2c_c8, int)      ✓      operator==(f2c_i4, f2c_c8)   ✗
//
// 于是 `float == c8` 有两个同样好的候选（内建 `operator==(float,float)` 与
// `operator==(c8,c8)`），两者都不比对方更优 —— 歧义。
//
// 原测试只做 `-fsyntax-only`。此处除完整矩阵外，还**跑起来断言比较结果**：
// 补镜像重载时把相等判成不等（或提升时丢了虚部）同样编得过。
//
// 迁自 tests/unit/test_scalar_vs_complex_comparison.py 的机理测试
// （test_the_runtime_compares_a_scalar_against_a_complex_both_ways）。
#include "runtime/common.h"

#include "check.h"

namespace {

// == 与 != 必须互补。这条对所有组合都成立，且**强于**"能编译"：它要求两个
// 运算符都真的被实例化并给出相反答案。
#define CMP_PAIR(LT, RT)                       \
    do {                                       \
        LT a{};                                \
        RT b{};                                \
        bool eq = (a == b);                    \
        bool ne = (a != b);                    \
        CHECK(eq == !ne);                      \
    } while (0)

}  // namespace

int main() {
    // ── 完整有序矩阵：每一对都 Fortran 合法（F2018 10.1.5.2.2 数值提升），
    //    两个方向都必须无二义。
    CMP_PAIR(f2c_r4, f2c_c8);    CMP_PAIR(f2c_r4, f2c_c16);
    CMP_PAIR(f2c_r8, f2c_c8);    CMP_PAIR(f2c_r8, f2c_c16);
    CMP_PAIR(f2c_i4, f2c_c8);    CMP_PAIR(f2c_i4, f2c_c16);
    // 裸字面量类型在某些 ABI 上与 typedef 是**不同类型**，必须单独给。
    CMP_PAIR(double, f2c_c8);    CMP_PAIR(double, f2c_c16);
    CMP_PAIR(int, f2c_c8);       CMP_PAIR(int, f2c_c16);
    // 复在左 —— 本来就有的那一侧，不许被带坏。
    CMP_PAIR(f2c_c8, f2c_r4);    CMP_PAIR(f2c_c8, f2c_r8);
    CMP_PAIR(f2c_c8, f2c_i4);    CMP_PAIR(f2c_c8, double);
    CMP_PAIR(f2c_c8, int);
    CMP_PAIR(f2c_c16, f2c_r4);   CMP_PAIR(f2c_c16, f2c_r8);
    CMP_PAIR(f2c_c16, f2c_i4);   CMP_PAIR(f2c_c16, double);
    CMP_PAIR(f2c_c16, int);
    // 复-复，两个方向。
    CMP_PAIR(f2c_c8, f2c_c8);    CMP_PAIR(f2c_c16, f2c_c16);
    CMP_PAIR(f2c_c8, f2c_c16);   CMP_PAIR(f2c_c16, f2c_c8);
    // 纯实/整 —— 必须保持可用。
    CMP_PAIR(f2c_r4, f2c_r4);    CMP_PAIR(f2c_r8, f2c_r8);
    CMP_PAIR(f2c_i4, f2c_i4);
    CMP_PAIR(f2c_r4, f2c_r8);    CMP_PAIR(f2c_r4, f2c_i4);
    CMP_PAIR(f2c_r8, f2c_i4);

    // ── 值断言：`clahqr.f:345` 的 `IF( TST.EQ.ZERO )` 就是第一组。
    //    标量提升为虚部为零的复数 —— 所以虚部为 0 时相等，非 0 时不等。
    {
        f2c_r4 tst = 0.0f;
        f2c_c8 zero(0.0f, 0.0f);
        f2c_c8 notzero(0.0f, 1.0f);
        CHECK(tst == zero);        // REAL 0.0 == COMPLEX (0,0) → 真
        CHECK(!(tst != zero));
        CHECK(tst != notzero);     // 虚部非零 → 不等（提升必须保留虚部）
        CHECK(!(tst == notzero));
    }
    {
        // double / int 字面量那一侧，同样要有真值语义。
        double d = 2.0;
        f2c_c8  c2(2.0f, 0.0f);
        f2c_c16 z2(2.0, 0.0);
        CHECK(d == c2);
        CHECK(d == z2);
        CHECK(2 != f2c_c8(2.0f, 1.0f));   // int 在左，虚部非零
    }
    {
        // 复在左的同一条语义（归零虚部才相等）。
        f2c_c8  c(3.0f, 0.0f);
        f2c_c16 z(3.0, 0.0);
        CHECK(c == 3.0f);
        CHECK(z == 3);
        CHECK(!(c == 3.5f));
    }

    return rt_check::done();
}
