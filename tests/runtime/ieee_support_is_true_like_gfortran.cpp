// `IEEE_SUPPORT_INF/NAN` 必须与 gfortran 一样恒为 `.TRUE.`。
//
// 语料事实：`ieeeck.f` 经 `USE, INTRINSIC :: IEEE_ARITHMETIC` 引入这些查询，
// gfortran 给模块过程 **mangled** 名（`__ieee_arithmetic_MOD_ieee_support_inf_4`），
// 而 deepf2c 发射裸 `ieee_support_inf_` —— 该符号不存在于任何地方。
// 修法是给运行期实现并登记（发射形态那一半在 tests/codegen_check/）。
//
// 断言比对的是运行库的**规范 `.TRUE.` 值**（`F2C_TRUE4`），不是字面量 `-1`：
// `.TRUE.` 的位模式按目标编译器不同（gfortran = 1 / ifort = -1，两者都实测过），
// 把它钉成某一个目标的数字会让测试只在那个目标下成立。
//
// 迁自 tests/unit/test_exponent_intrinsic_is_inlined.py 的第 5 个测试
// （test_ieee_support_is_true_like_gfortran）。
#include "runtime/common.h"

#include "check.h"

int main() {
    // 四个类型各一条重载：REAL(4) / REAL(8) / COMPLEX(4) / COMPLEX(8)。
    const float    f = 0.0f;
    const double   d = 0.0;
    const f2c_c8   c{};
    const f2c_c16  z{};

    // 规范值：目标编译器的 `.TRUE.`（gfortran 1 / ifort -1）。
    const int want = (int)F2C_TRUE4.val;

    CHECK_EQ((int)f2c::ieee_support_inf(f), want);
    CHECK_EQ((int)f2c::ieee_support_inf(d), want);
    CHECK_EQ((int)f2c::ieee_support_inf(c), want);
    CHECK_EQ((int)f2c::ieee_support_inf(z), want);

    CHECK_EQ((int)f2c::ieee_support_nan(f), want);
    CHECK_EQ((int)f2c::ieee_support_nan(d), want);
    CHECK_EQ((int)f2c::ieee_support_nan(c), want);
    CHECK_EQ((int)f2c::ieee_support_nan(z), want);

    // 反向红线：两个查询的**语义**要一致（同为 .TRUE.），且都不许是 `.FALSE.`。
    // 若某个重载错返回 `F2C_FALSE4`，上面按 `want` 的断言已能抓到；这一条把
    // 「F2C_TRUE4 恰好等于 F2C_FALSE4」这种退化也排除掉。
    CHECK((int)F2C_TRUE4.val != (int)F2C_FALSE4.val);

    return rt_check::done();
}
