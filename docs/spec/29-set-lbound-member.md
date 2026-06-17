# 29: Replace `_lb[n]` raw access with `set_lbound()` member function

## 问题描述

生成的 C++ 代码中，COMMON 块数组的非 1 下界信息仅以注释形式记录（如 `// a._lb[0] = 0`），没有实际的成员函数调用。
同时 `_fmt_1based()` 在 `lb != 1` 时会生成 `idx + (1-lb)` 的偏移修正，假定 C++ `_lb[dim]` 始终为 1。

## 解决方案

1. 在 `array_v2.h` 中添加 `set_lbound(int dim, int val)` 成员函数，底层设置 `_lb[dim] = val`
2. 在 `generator.py` 的 COMMON 块变量声明处，将注释变为实际的 `set_lbound()` 调用，且在 `F2C_COMMON` 绑定之后发出（避免被 `_bind()` 的 `_lb.fill(1)` 覆盖）
3. 移除 `_bind()` 中冗余的 `_lb.fill(1)`（构造器已做）
4. 新增 `_has_explicit_lb` 集合追踪已发出 `set_lbound` 的变量
5. 修改 `_fmt_1based()`：当变量在 `_has_explicit_lb` 中时，直接返回原始 Fortran 索引（因为 `operator()` 内部的 `i - _lb[dim]` 已由 `set_lbound` 正确设置）

## 修改文件

- `deepf2c/runtime/array_v2.h` — 添加 `set_lbound()`, 移除 `_bind()` 中的冗余 `_lb.fill(1)`
- `deepf2c/codegen/generator.py` — COMMON 块发出 `set_lbound` 调用；`_fmt_1based()` 适配显式下界
