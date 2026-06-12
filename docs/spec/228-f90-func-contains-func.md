# 确认：F90 SUBROUTINE CONTAINS Function/Subroutine 支持

## 概述

测试 `f90_func_contains_func.f90` 在已有的 CONTAINS lambda 生成机制下通过，无需额外代码修改。

## 测试内容

`f90_func_contains_func.f90` 测试以下 F90 场景：

- 主程序 `main` 调用子程序 `example`
- 子程序 `example` 包含一个 `CONTAINS` 定义的内部函数 `adder(a, b)` 和内部子程序 `myprint(a)`
- `adder` 是 `integer function`，通过 `[&]` lambda 捕获访问宿主变量
- `myprint` 是内部子程序，通过 `[&]` lambda 捕获
- 生成代码中函数 `adder` 生成带返回值的 lambda，子程序 `myprint` 生成 `void` 返回的 lambda

## 技术实现

已有机制（spec 54, 80, 208, 209, 210）共同支持此测试：

1. **CONTAINS 子程序 → C++ lambda**（spec 54）：内部函数/子程序均生成为 `[&]` lambda
2. **函数名正确调用**（spec 80/208）：`a = adder(a,b)` 正确生成 `a = ADDER(&_f2c_tmp_0, &_f2c_tmp_1);`
3. **状态正确恢复**（spec 209）：`_is_function` 和 `current_function` 在 lambda 生成后正确恢复
4. **内部子程序调用**（spec 210/211）：`call myprint(a)` 正确生成 `MYPRINT(&a);`

## 输出验证

Fortran（ifort）输出与 C++ 输出逐行 `rstrip()` 对比一致：

- Fortran 输出：`32`
- C++ 输出：`32`

## 影响范围

- ✅ `f90_func_contains_func` — 从 C++编译失败 → PASS

## 状态

| 状态 | 数量 |
|------|------|
| ❌ C++编译失败 (build) | 42 |
| ❌ convert失败 | 39 |
| ⚠ 输出不一致 (DIFF) | 141 |
| ⊘ 黑名单 (blacklist) | 51 |
| ✅ 已完成 (PASS) | 374 |
| **总计** | **647** |
