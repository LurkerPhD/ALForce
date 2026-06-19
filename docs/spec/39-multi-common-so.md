# 39: COMMON shared-object multi-file test (multi_common_so)

## 问题描述

新增测试验证多文件混合编译场景下 COMMON 块在 C++ 和 Fortran 之间的共享：
- `main.f` → 转换为 C++
- `data.f` + `display.f` → 保持原生 Fortran
- `data.f` 写入 COMMON /data/ 的值，`display.f` 读取同一 COMMON

## 解决方案

按照 `multi_common_3` 的模式创建新测试：
- `f2c_convert.txt` 仅列出 `main.f`（转换为 C++）
- CMakeLists.txt 使用 C++ 链接器（HAS_MAIN_CONVERTED）
- native Fortran 文件添加 `-fPIE` 编译标志
- CTest 使用 `f2c_diff.py` 比较混合可执行文件与纯 Fortran 可执行文件输出

验证了 C++ 调用 Fortran 子程序、Fortran 间共享 COMMON 块、跨语言链接等场景。

## 修改文件

- `tests/multi_common_so/` — 新测试套件（main.f, data.f, display.f, CMakeLists.txt, f2c_convert.txt）
