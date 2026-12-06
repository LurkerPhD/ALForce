// gfortran 的 fortran_array 描述符镜像：offset = -(total-1)，1 基列主序写落到
// 原生读取方算出的扁平偏移上（+1/-1 相消）。
//
// 与 fortran_descriptor_ifort.cpp 成对：这一对各自 `#define` 一个 ABI 宏，
// 因为描述符的布局是**编译期**由 `F2C_ABI_GFORTRAN` / `F2C_ABI_IFORT` 决定的
// （`runtime/fortran_descriptor.h`）。同一份 .cpp 里两种布局无法共存，故拆成
// 两个探针 —— 它们各自在自己的 TU 里定义宏，与本 build 用的编译器无关。
//
// 迁自 tests/unit/test_fortran_descriptor.py 的
// `test_gfortran_offset_negative_total_minus_one`。
#ifndef F2C_COMPILER_GFORTRAN
#define F2C_COMPILER_GFORTRAN
#endif
#ifndef F2C_ABI_GFORTRAN
#define F2C_ABI_GFORTRAN
#endif
#include "runtime/common.h"
#include "runtime/fortran_descriptor.h"

#include "check.h"

int main() {
    // 2x3, NOT 2x2, and that is the point.  The offset formula is
    // `-(1 + e0 + e0*e1 + ...)` over the rank extents, and an earlier
    // `-(total-1)` version COINCIDES with it for shapes where `1+e0 ==
    // total-1` -- 2x2 is exactly such a shape (both give -3).  A 2x2 probe
    // therefore passes against the wrong formula; migrating this test as-is
    // would have carried that hole across.  For 2x3 the two disagree:
    // 1+e0 = 3, total-1 = 5, so the assertion below separates them.
    f2c::fortran_array<f2c_r4, 2> g;
    g.resize(2, 3);
    CHECK_EQ((long)g.offset, -3L);
    CHECK_EQ((long)g.size(), 6L);

    // 1-based column-major writes land at the flat offsets the native reader
    // computes as data[offset + flat] (the +1/-1 pair cancels):
    // g(2,3) is flat (2-1) + (3-1)*2 = 5.
    g(1, 1) = 10;
    g(2, 3) = 40;
    CHECK_EQ((int)g.base()[0], 10);
    CHECK_EQ((int)g.base()[5], 40);

    return rt_check::done();
}
