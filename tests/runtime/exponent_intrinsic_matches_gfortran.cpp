// `f2c::exponent` 的语义必须与 gfortran 的 `EXPONENT` 逐例一致。
//
// 语料事实（eddM2 baseline 链接失败，`SRC/strsyl3.cpp:243`，源码 `strsyl3.f:488`）：
//
//     INTRINSIC          ABS, EXPONENT, MAX, MIN, REAL
//     ...
//     BUF = BUF*2.E0**EXPONENT( SCALOC )
//
// 发射成
//
//     buf = buf * f2c::pow(2.E0f, F2C_ABI_PROC(exponent)(f2c_arg(scaloc)));
//
//     ld: undefined reference to `exponent_'
//
// **根因是内建表不完整**：`EXPONENT` 只在 `INTEGER_RETURNING_INTRINSICS`（那
// 是"返回什么类型"的表），**不在 `FORTRAN_INTRINSIC_TO_C` / `INTRINSIC_NAMES`**
// （那才是"这是不是一个内建"的判据）。于是 `is_intrinsic=False`，走用户过程调用。
//
// `INTRINSIC` 属性声明**不是**原因 —— 受控实测：**去掉声明同样错**。
//
// **修法**：给出运行期实现并登记。Fortran 规定 `EXPONENT(X)` 返回 e 使
// `X = f * 2**e` 且 `0.5 <= |f| < 1`（F2018 16.9.75）—— 正是 C 的 `frexp` 指数。
//
// 结果 kind 是 DEFAULT integer（与 NINT/LEN 同理：结果 kind 不出现在实参里），
// 所以用 `{w}` 占位由调用方命名宽度。
//
// 本探针钉住**语义**那一半（发射形态那一半在 tests/codegen_check/）。
// 期望值来自编译并运行 gfortran，不是标准条文。
//
// 迁自 tests/unit/test_exponent_intrinsic_is_inlined.py 的第 1 个测试
// （test_the_runtime_exponent_matches_gfortran）。
#include "runtime/common.h"

#include "check.h"

namespace {

struct Case {
    float arg;
    int want;
};

// (argument, gfortran EXPONENT) —— 逐个编译运行 gfortran 实测所得。
constexpr Case CASES[] = {
    {1.0f, 1}, {0.5f, 0}, {2.0f, 2}, {0.75f, 0}, {0.0f, 0},
    {8.0f, 4}, {0.125f, -2}, {-3.0f, 2}, {1.5f, 1},
};

}  // namespace

int main() {
    // 结果 kind 由调用方命名：这里两种宽度都要给出同一个指数。
    for (const Case& c : CASES) {
        CHECK_EQ((int)f2c::exponent<f2c_i4>(c.arg), c.want);
        CHECK_EQ((int)f2c::exponent<f2c_i8>(c.arg), c.want);
    }

    // 反向红线：负数不能丢符号 —— `-3.0` 的指数是 2（|−3| = 0.75·2²）。
    // 若实现写成 `ilogb`（返回 |x| 的指数但以 1 为界）会得到 2 之外的答案。
    CHECK_EQ((int)f2c::exponent<f2c_i4>(-0.5f), 0);    // 0.5·2^0
    CHECK_EQ((int)f2c::exponent<f2c_i4>(-8.0f), 4);    // 0.5·2^4
    // `0.0` 是 `frexp` 的边界（它返回 0，指数未定义）—— Fortran 要求 0。
    CHECK_EQ((int)f2c::exponent<f2c_i4>(0.0f), 0);
    // double 侧同一条实现（`static_cast<double>` 提升）。
    CHECK_EQ((int)f2c::exponent<f2c_i4>(1.0), 1);
    CHECK_EQ((int)f2c::exponent<f2c_i4>(0.125), -2);

    return rt_check::done();
}
