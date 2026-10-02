// ETIME 的每一种可发射宽度都必须有重载。
//
// `f2c::etime` 原先只声明了 `f2c_r4*` 两个重载（CALL 形式与 FUNCTION 形式），
// 没有 `f2c_r8*`。i8 配置（`--int8 --real8`）下，源里的默认 `REAL` 变 `f2c_r8`，
// `t1 = ETIME(T)` 于是发射成 `f2c::etime(tarray.data())` 而实参是 `double*` ——
// 没有匹配的重载，整个翻译单元编不过。
//
// 这个缺口长期不可见，是因为唯一覆盖 ETIME 的 e2e 用例写的是
// `real(kind=4) array(2)`（显式 4 字节），`--real8` 下仍是 `f2c_r4`，恰好命中
// 那个唯一重载 —— 它是靠显式宽度绕过 r8，不是覆盖了 r8。
//
// 探针直接调 runtime，所以它同时钉住两件事：
//   1) 每种宽度都有重载（编不过就是失败）；
//   2) 两种形式彼此一致 —— FUNCTION 形式返回的就是两个槽位之和，且槽位非负。
//      gfortran 的契约是 ARRAY(1)=user、ARRAY(2)=system、返回值=总和。
//
// 不比绝对秒数：墙钟不可复现。比的是**同一实现内的恒等式**
// `total == array[0] + array[1]`，它对两个宽度都必须成立。
#include "check.h"

// common.h 提供 f2c_r4/f2c_r8 类型定义并引入 intrinsics.h —— 直接 include
// intrinsics.h 会在 `f2c_r8 does not name a type` 上停住（生成码也是这个顺序）。
#include "runtime/common.h"

#include <type_traits>

namespace {

// 两个宽度共用一套断言。`T` 只为把重载挑出来 —— 宽度不同才算覆盖，
// 所以下面**必须**分别用 float 和 double 各实例化一次。
template <typename T>
void exercise_subroutine_form(const char* what) {
    T slots[2] = {T(-1), T(-1)};
    T total = T(-1);
    f2c::etime(slots, &total);

    std::fprintf(stderr, "[etime %s] slots=%g,%g total=%g\n", what,
                 static_cast<double>(slots[0]),
                 static_cast<double>(slots[1]),
                 static_cast<double>(total));

    CHECK(slots[0] >= T(0));
    CHECK(slots[1] >= T(0));
    // 子程序形式自己写的值：total = slots[0] + slots[1]。
    CHECK_EQ(static_cast<double>(total),
             static_cast<double>(slots[0]) + static_cast<double>(slots[1]));
}

template <typename T>
void exercise_function_form(const char* what) {
    T slots[2] = {T(-1), T(-1)};
    // FUNCTION 形式：`T1 = ETIME(T)`。返回槽位被写满后的总和。
    T total = f2c::etime(slots);

    std::fprintf(stderr, "[etime fn %s] slots=%g,%g total=%g\n", what,
                 static_cast<double>(slots[0]),
                 static_cast<double>(slots[1]),
                 static_cast<double>(total));

    CHECK(slots[0] >= T(0));
    CHECK(slots[1] >= T(0));
    CHECK_EQ(static_cast<double>(total),
             static_cast<double>(slots[0]) + static_cast<double>(slots[1]));
}

}  // namespace

int main() {
    // 4 字节宽度（今天就有）。
    exercise_subroutine_form<float>("r4/sub");
    exercise_function_form<float>("r4/fn");

    // 8 字节宽度 —— 这正是缺的那两个重载。i8 配置会把默认 REAL 发射成
    // f2c_r8 并调用它们，所以缺了就是 `no matching function for call to
    // ‘etime(double*)’`。
    exercise_subroutine_form<double>("r8/sub");
    exercise_function_form<double>("r8/fn");

    // 返回值类型也必须跟宽度走，否则调用点会被静默截断。
    static_assert(std::is_same_v<decltype(f2c::etime(
                                     static_cast<float*>(nullptr))), float>,
                  "etime(float*) must return float");
    static_assert(std::is_same_v<decltype(f2c::etime(
                                     static_cast<double*>(nullptr))), double>,
                  "etime(double*) must return double");

    return rt_check::done();
}
