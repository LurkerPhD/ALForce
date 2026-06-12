# 修复：空 DO 循环体变量作用域问题

## 概述

修复 `test/do_empty.f90` 中空 DO 循环体的代码生成问题。问题出在 DO 循环变量 `i` 被声明为 for 语句的局部变量，导致循环结束后无法通过变量名访问其值（Fortran 语义要求循环变量在循环结束后仍可访问）。

## 测试内容

`do_empty.f90` 测试以下场景：

- **空 DO 循环**：`do i=1,10; enddo`，循环体为空，循环结束后 `counter` 不受影响
- **空 DO 循环后访问循环变量**：`do i=1,5; enddo; write(*,*) i`，验证循环结束后 `i` 的值为 6
- **空 DO WHILE 构造**：`do while(counter<5) ... enddo`，验证 DO WHILE 正常工作

预期输出：
```
counter:  0
i after loop:  6
final counter:  5
```

## 问题分析

### 根因

在 `generator.py` 的 `_emit_do()` 方法中，DO 循环变量被声明为 for 语句的局部变量（line 6834）：

```cpp
for (f2c_integer i = 1; i <= 5; i += 1) {
}
write(6, ...), i;  // 错误：i 不在作用域内
```

Fortran 中，DO 循环变量在循环结束后保留其最终值（`i = 6`），可在后续代码中正常使用。但 C++ 中，在 for 语句初始化部分声明的变量在循环结束后即超出作用域。

`_do_vars` 机制负责跟踪需要在 for-init 中内联声明的 DO 循环变量。然而，对于已经在 `integer :: i, counter` 中**显式声明**的变量，内联声明会导致变量脱离作用域。

### 修改策略

在 `_emit_program()`、`_emit_subroutine()` 和 `_emit_function()` 中，收集隐式变量名称后，将 `_do_vars` 中已显式声明的变量移除。这样：

1. **显式声明的 DO 循环变量** → 从 `_do_vars` 移除 → 通过普通声明路径输出 → for 语句使用 `for (i = 1; ...)`（不重声明）→ 作用域持续到函数结尾
2. **隐式声明的 DO 循环变量** → 保留在 `_do_vars` → 内联声明在 for-init 中 → 行为不变

## 文件变更

| 文件 | 变更类型 | 说明 |
|------|----------|------|
| `deepf2c/codegen/generator.py` | 修改 | `_emit_program`、`_emit_subroutine`（两处）和 `_emit_function` 四处在 `_collect_stmt_names` 后添加 `self._do_vars -=` 语句，移除已显式声明的 DO 循环变量 |
| `docs/spec/215-do-empty-loop-variable-scope.md` | 新增 | 本文档 |
| `PROGRESS.md` | 修改 | do_empty 从 `❌ C++编译失败` 移至 `✅ 已完成`；统计数据更新 |

## 影响范围

- 直接影响：do_empty 通过测试
- 间接影响：所有在显式声明（`integer :: i` 等）后用作 DO 循环变量的代码——它们的循环变量现在在循环结束后保持正确的作用域
- 不影响隐式类型变量的 DO 循环（仍内联声明）

## 状态

- [x] do_empty PASS
