// 每个 model inquiry 内建都要给出 gfortran 给的答案,两种宽度都对。
//
// 这些值不是"实现定义的细节":`LAPACK` 用它们算 PARAMETER,
// `radix(0._wp)**max(minexponent(0._wp)-1, ...)` 之类。答错就是数值错。
//
// 迁自 tests/unit/test_runtime_width_paths_compile.py 的
// test_model_inquiry_intrinsics_match_gfortran。
#include "runtime/common.h"

#include "check.h"

int main() {
    const float f = 0.f;      // REAL*4, as the emitter spells a default real
    const double d = 0.0;     // REAL*8

    CHECK_EQ((int)f2c::model_radix(f), 2);
    CHECK_EQ((int)f2c::model_digits(f), 24);
    CHECK_EQ((int)f2c::model_precision(f), 6);
    CHECK_EQ((int)f2c::model_range(f), 37);
    CHECK_EQ((int)f2c::model_minexponent(f), -125);
    CHECK_EQ((int)f2c::model_maxexponent(f), 128);

    CHECK_EQ((int)f2c::model_radix(d), 2);
    CHECK_EQ((int)f2c::model_digits(d), 53);
    CHECK_EQ((int)f2c::model_precision(d), 15);
    CHECK_EQ((int)f2c::model_range(d), 307);
    CHECK_EQ((int)f2c::model_minexponent(d), -1021);
    CHECK_EQ((int)f2c::model_maxexponent(d), 1024);

    return rt_check::done();
}
