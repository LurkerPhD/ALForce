# 37: Setup Intel environment in f2c_diff.py for multi-file C++ executables

## 问题描述

`multi_common_3` 等测试将部分 .f 文件转为 C++，其余保留为 Fortran 原生编译。C++ 可执行文件链接了 ifort 编译的 Fortran 目标文件，运行时需要 `libifcoremt.so.5` 等 Intel 运行库。`f2c_diff.py` 被 CTest 直接调用时没有设置 `LD_LIBRARY_PATH`，导致动态链接失败、输出为空，产生 DIFF。

同时部分 ifort 可执行文件在此 CPU 上触发 SIGILL 后输出为空，优先使用缓存的 Fortran 输出可避免此问题。

## 解决方案

在 `f2c_diff.py` 中添加 Intel oneAPI 环境初始化函数 `_get_intel_env()`，在 `run_exe()` 中将 Intel 环境变量注入子进程。同时优先使用缓存的 `.txt` 输出文件（存在时跳过运行可执行文件），避免 SIGILL 问题。

## 修改文件

- `tests/cmake/f2c_diff.py` — 添加 Intel 环境初始化，`run_exe()` 传递环境变量，优先使用缓存
