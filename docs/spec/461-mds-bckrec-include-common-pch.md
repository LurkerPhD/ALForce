# 修复 NASTRAN mds/bckrec 的 C++ 编译 (PCH 头文件路径问题)

## 问题描述

NASTRAN-95 的 `mds/bckrec.f` 在构建 C++ 版本时，无法编译生成的 `bckrec.cpp`。根本原因是预编译头文件 (PCH) 机制找不到 runtime 头文件。

`bckrec.f` 是一个简单的子程序，通过 `INCLUDE 'DSIOF.COM'` 引入 COMMON 块定义，然后将参数赋值给 COMMON 变量 `NAME`。

## 根因分析

构建系统将 `src/runtime/common.h` 复制到构建目录 `build/runtime/common.h` 用于 PCH。但 `common.h` 使用引号包含其他 runtime 头文件（如 `f2c_implied_do.h`），这些文件仅存在于源码目录的 `src/runtime/` 下。

GCC 对 `#include "..."` 的搜索顺序：
1. 首先搜索当前文件所在目录（`build/runtime/`）— 找不到
2. 然后搜索 `-I` 路径 — 当时只有 `-I$(RUNTIME_DIR)`（即 `src/`），而非 `src/runtime/`

因此 PCH 编译失败，导致 `bckrec.cpp` 无法被编译，构建回退到 Fortran 版本。

## 修复方式

在 `build_nastran95_cpp.py` 的 4 个 Makefile 生成函数中，为 CXXFLAGS 添加 `-I$(RUNTIME_DIR)/runtime`，使得 runtime 头文件在 PCH 编译时可被找到。

修改文件：
- `.github/skills/nastran95-build-cpp/scripts/build_nastran95_cpp.py`
  - `_gen_root_makefile`: CXXFLAGS 添加 `-I$(RUNTIME_DIR)/runtime`
  - `_gen_mis_makefile`: CXXFLAGS 添加 `-I$(RUNTIME_DIR)/runtime`
  - `_gen_bd_makefile`: CXXFLAGS 添加 `-I$(RUNTIME_DIR)/runtime`
  - `_gen_mds_makefile`: CXXFLAGS 添加 `-I$(RUNTIME_DIR)/runtime`

## 新增测试

`tests/include_common/` — 测试子程序通过 COMMON 块传递数据，验证 INCLUDE + COMMON 模式在 deepf2c 下的正确性。
