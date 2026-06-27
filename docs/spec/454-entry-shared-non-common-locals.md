# 454: ENTRY 共享非 COMMON 局部变量

## 问题描述

Fortran 的 ENTRY 点共享父程序的局部变量栈帧。当父程序设置局部变量后返回，再调用 ENTRY 点时，ENTRY 应能访问之前设置的局部变量值。

在 deepf2c 中，每个 ENTRY 点生成为独立的 C++ 函数，局部变量被重新声明为独立的栈变量，导致状态丢失。

例如 `tests/gap_basglb.f`：
```fortran
SUBROUTINE BASGLB
DIMENSION TL(3,3)
TL(1,1) = 42.0       ! 在父程序中设置
RETURN
ENTRY GLBBAS
PRINT *, TL(1,1)     ! 预期 42.0，实际为 0.0
RETURN
END
```

## 根因

代码生成器将 ENTRY 生成为独立 C++ 函数时，父程序的局部变量在每个入口函数中重新声明为局部栈变量，而非共享存储。

COMMON 变量已通过 `F2C_COMMON` 宏正确共享。SAVE 变量已通过文件作用域静态变量机制共享。

## 修复方案

将非 COMMON、非 PARAMETER、非 SAVE、非 EQUIVALENCE、非 DATA 初始化的局部变量提升到文件作用域静态变量，使其在父程序和所有 ENTRY 函数间共享。

### 机制

1. **新增 `_emit_entry_shared_locals()` 辅助方法**：扫描单元体的声明，收集需要共享的局部变量，生成文件作用域静态声明。
2. **修改 `_emit_unit`**：在 Subroutine 和 Function 分支调用辅助方法，将结果传递给 `_emit_subroutine`、`_emit_subroutine_entry`、`_emit_function`、`_emit_function_body_entries`。
3. **修改 `_emit_subroutine`**：接受新的共享局部变量参数，跳过对应声明，改为 `auto&` 引用。
4. **修改 `_emit_subroutine_entry`**：两个路径（无参数路径和有参数路径）跳过共享变量声明，改为 `auto&` 引用。
5. **修改 `_emit_function`**：接受并传递共享局部变量参数。
6. **修改 `_emit_function_body_entries`**：接受共享局部变量参数，跳过对应隐式变量检测，注册类型到 `_local_var_types`。

### 排除规则

以下变量不会被提升：
- COMMON 变量（已通过 `F2C_COMMON` 共享）
- SAVE 变量（已通过文件级静态变量共享）
- PARAMETER 常量
- EXTERNAL 变量
- EQUIVALENCE 变量
- DATA 初始化的变量（DATA 值在局部作用域处理）
- 函数/子程序参数（通过 ABI 传递）

### 命名约定

文件作用域静态变量命名：`_f2c_shared_{func_name}_{var_name}`

## 文件变更

- `src/codegen/generator.py`
  - 新增 `_emit_entry_shared_locals()` 方法
  - 修改 `_emit_unit()`：收集并传递共享局部变量
  - 修改 `_emit_subroutine()`：接受并使用共享局部变量
  - 修改 `_emit_subroutine_entry()`：两个路径均跳过共享变量声明
  - 修改 `_emit_function()`：接受并传递共享局部变量
  - 修改 `_emit_function_body_entries()`：接受并使用共享局部变量

## 测试

- `pypy3 run.py gap_basglb --int8` → PASS
- `pypy3 run.py entry_1 --int8` → PASS
- `pypy3 run.py entry_sub_1 entry_sub_2 entry_sub_3 --int8` → PASS
- `pypy3 run.py entry_fun_1 entry_fun_2 entry_fun_3 --int8` → PASS
- 全量回归 `pypy3 run.py --int8` → 717 PASS, 0 DIFF, 2 FAIL (gap tests), 29 Skip
