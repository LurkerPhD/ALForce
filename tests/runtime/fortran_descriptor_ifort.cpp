// ifort 的 fortran_array 描述符镜像：ALLOCATE 置 base_addr 与已分配的 flags 标记。
//
// 与 fortran_descriptor_gfortran.cpp 成对 —— 见那个文件说明为什么必须拆成
// 两个探针（描述符布局由 `F2C_ABI_*` 在**编译期**决定）。
//
// 迁自 tests/unit/test_fortran_descriptor.py 的
// `test_ifort_base_addr_and_flags`。
#define F2C_COMPILER_IFORT
#define F2C_ABI_IFORT
#include "runtime/common.h"
#include "runtime/fortran_descriptor.h"

#include "check.h"

int main() {
    f2c::fortran_array<f2c_r4, 2> g;
    g.resize(2, 2);
    // 0x40000085
    CHECK_EQ((long)g._flags, 1073741957L);
    CHECK_EQ((long)g._rank, 2L);
    CHECK_EQ((long)g.size(), 4L);

    g(1, 1) = 10;
    CHECK_EQ((int)g.base()[0], 10);

    return rt_check::done();
}
