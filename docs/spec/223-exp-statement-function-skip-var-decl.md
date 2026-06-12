# `exp.f` 语句函数变量声明冲突修复

## 问题描述

`test/exp.f` 定义了一个语句函数 `tanh`，同时 `tanh` 也被声明为 `real*8` 变量：

```fortran
real*8 tanh, x
tanh(x)=(exp(x)-exp(-x))/(exp(x)+exp(-x))
write(*,*)tanh(x)
```

代码生成时，`tanh` 先被作为变量声明（`f2c_r8 tanh = {0};`），随后又被作为语句函数生成 lambda（`auto tanh = [](...) {...};`），导致 C++ 编译失败：
```
error: conflicting declaration 'auto tanh'
note: previous declaration as 'f2c_r8 tanh'
```

## 修复方法

在 `deepf2c/codegen/generator.py` 中，收集语句函数名（`_sf_names`）后，将其加入 `_emit_declaration` 的 `skip_names` 参数，避免为语句函数名生成重复的变量声明。

涉及四个 `_emit_declaration` 调用点：
1. `_emit_subroutine` — 普通子程序
2. `_emit_function` — 函数子程序（主路径）
3. `_emit_subroutine_entry` — ENTRY 子程序入口
4. `_emit_function` 中的显式声明处理（body entries 路径）

## 涉及文件

| 文件 | 修改 |
|------|------|
| `deepf2c/codegen/generator.py` | 在4处 `_emit_declaration` 调用中添加 `_sf_names` 到 `skip_names` |

## 影响范围

- **修复成功**: 所有含语句函数的测试，若语句函数名与变量声明名冲突
- **回归风险**: 低 — 仅跳过语句函数名的重复声明，不影响正常变量声明

## 测试结果

```
Phase 1: Configure ... ✓
Phase 2: Fortran Build ... ✓ (cached)
Phase 3: Convert ... ✓
Phase 4: C++ Build ... ✓
Phase 5: Compare ... PASS
```
