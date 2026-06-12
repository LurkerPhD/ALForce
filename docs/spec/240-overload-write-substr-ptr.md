# 修复 CHARACTER 数组参数字符串赋值的指针访问

## 问题描述

`test/overload.f` 是一个 F77 程序，包含一个 `CHARACTER*1 Y(*)` 数组参数的子例程，其字符串子串赋值语句 `Y(1:1)=X(...)` 生成 C++ 代码时使用了错误的成员访问运算符。

## 根因分析

`codegen/generator.py` 中 `_emit_assignment()` 方法的字符子串赋值分支（`str(lo:hi) = expr`）在生成 `write_substr` 调用时，始终使用 `.` 运算符：

```python
self._emit(f'{name}.write_substr({lo}, {hi}, {val_str});')
```

然而，当变量是 `void*` 数组参数时（如 `f2c::fstring<1>* y`），`name` 是指针类型，必须使用 `->` 运算符才能正确调用成员方法。

## 修复方案

### 1. 新增指针变量追踪

在 `CppGenerator` 中添加 `_ptr_vars` 集合，追踪所有通过 `void*` 转型为指针类型的变量。

**初始化位置**：
- `_emit_program()`
- `_emit_subroutine()`
- `_emit_function()`
- `_emit_contained_subprogram_as_lambda()`

**填充位置**：在所有 `void* → pointer` 转型处添加 `self._ptr_vars.add(pname_low)`：
- `_emit_contained_subprogram_as_lambda()`：optional 参数和 array 参数转型
- `_emit_subroutine()`：POINTER 参数、optional 参数、array 参数和 host var array 转型
- `_emit_function()`：array 参数和 host var array 转型

### 2. 修复 `_emit_assignment` 的成员访问运算符

在字符子串赋值分支中，根据变量是否在 `_ptr_vars` 中选择 `.` 或 `->`：

```python
accessor = "->" if name in getattr(self, "_ptr_vars", set()) else "."
self._emit(f'{name}{accessor}write_substr({lo}, {hi}, {val_str});')
```

## 涉及文件

| 文件 | 修改 |
|------|------|
| `deepf2c/codegen/generator.py` | 新增 `_ptr_vars` 集合；在四处 scope 初始化中设置；在六处 void*→pointer 转型处填充；修改 `_emit_assignment` 使用 `accessor` |

## 验证

- `test/overload.f`：从 ❌ C++编译失败 → ✅ PASS
- 已有 PASS 测试无回归
