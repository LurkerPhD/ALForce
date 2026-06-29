# ETIME 内建子程序支持

## 问题描述

`mds/cputim.f` 中调用了 gfortran 内建子程序 `ETIME(ARRAY, TOTIM)`，该子程序返回用户态和内核态 CPU 时间。DeepF2C 之前的生成器将其视为外部子程序，生成 `extern "C" void etime_(void*, void*)` 的声明和调用，导致链接错误。

## 改动文件

### `src/runtime/intrinsics.h`

- 增加 `<sys/times.h>` 和 `<unistd.h>` 头文件引用
- 增加 `f2c::etime(f2c_real* array, f2c_real* totim)` 函数，使用 POSIX `times()` 系统调用实现 ETIME 功能

### `src/codegen/generator.py`

- 在 intrinsic subroutine 处理分支中增加 `ETIME` 的处理（在 `CPU_TIME` 之后）
- 正确构建参数表达式：数组参数传递 `.data()`，标量参数传递 `&var`

### `tests/gap_etime.f`

- 新增最小案例，测试 `CALL ETIME(ARRAY, TOTIM)` 的转换和运行
