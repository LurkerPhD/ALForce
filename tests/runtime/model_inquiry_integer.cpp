// `f2c::model_range` 的 INTEGER 语义必须与 gfortran 的 `RANGE` 一致。
//
// `RANGE` 的实参既可以是 REAL 也可以是 INTEGER（F2018 16.9.166：
// `RANGE(INTEGER(k) or REAL(k) or COMPLEX(k))`）。整数侧原先借用实数侧的
// 推导 `max_exponent10 - 1`，而整数的 `max_exponent10` 是 0 —— 于是
// `RANGE(1)` 答 -1，模型却是 9。
//
// 缺陷现场（`gap_local_param_intrinsic_expr`，`-i8`）：
//
//     INTEGER, PARAMETER :: BUFFER_LEN = RANGE(VAL) + 2   ! V 是 INTEGER 哑元
//     IF (N == RANGE(1) + 2) ...                          ! N 由常量的值填
//     打印 "FAIL: buffer_len = 20"                         而 gfortran 打印 OK
//
// 常量那侧（`src/param_expr` 的折叠）答 18/20 是对的，是**语句级调用**这一侧
// 答错，两边对不上，守卫自然为假。同一个 `model_range<T>` 的 REAL 分支不受影响。
//
// 期望值来自**编译并运行 gfortran** 实测（含 `-fdefault-integer-8`：显式 kind
// 的答案不随默认宽度变），不是标准条文。
//
// 整数侧用 `digits10`：RANGE(X) 定义为"最大的 r 使 10**r 可表示"，对整数就是
// "能原样表示的十进制位数"，正是 `digits10`。逐宽度实测吻合：
// 2/4/9/18/38（INTEGER(1/2/4/8/16)）。
//
// 这里也钉住 i1/i2/i16 —— 端到端那侧（tests/e2e_single 的 variant）只能覆盖
// 默认宽度与显式 INTEGER(4)/(8)，够不到窄/宽整数。
#include "runtime/common.h"

#include "check.h"

namespace {

// (T, gfortran RADIX/DIGITS/RANGE) —— 逐宽度编译运行 gfortran 实测所得。
template <typename T>
void check_int_model(int want_digits, int want_range) {
    CHECK_EQ((int)f2c::model_radix(T(1)), 2);
    CHECK_EQ((int)f2c::model_digits(T(1)), want_digits);
    CHECK_EQ((int)f2c::model_range(T(1)), want_range);
}

}  // namespace

int main() {
    check_int_model<f2c_i1>(7, 2);
    check_int_model<f2c_i2>(15, 4);
    check_int_model<f2c_i4>(31, 9);
    check_int_model<f2c_i8>(63, 18);
    check_int_model<f2c_i16>(127, 38);

    // 反向红线：实数侧不能被整数分支带偏 —— MAXEXPONENT 与 RANGE 在实数上是
    // 两个不同的量（128 vs 37），若整数分支误接了实数模型，或实数分支被写反，
    // 这里立刻失败。
    CHECK_EQ((int)f2c::model_range(0.0f), 37);
    CHECK_EQ((int)f2c::model_maxexponent(0.0f), 128);
    CHECK_EQ((int)f2c::model_range(0.0), 307);
    CHECK_EQ((int)f2c::model_maxexponent(0.0), 1024);

    return rt_check::done();
}
