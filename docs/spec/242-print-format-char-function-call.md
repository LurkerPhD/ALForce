# test/print.f PASS — PRINT 格式中使用外部 CHAR 函数调用 + fstring {0} 初始化歧义

## 问题描述

`test/print.f` 是一个综合 PRINT 语句测试，包含：

1. `PRINT *, 12, 'Zpq'` — 列表导向输出
2. `PRINT 10, 34, 'Jel'` — FORMAT 标签
3. `PRINT '(a3,i2)', 'OwM', 56` — 内联格式字符串
4. `PRINT fmt, 'TvDp', 7` — 变量格式
5. `PRINT dynfmt(i), i+8` — 外部 CHAR 函数返回格式字符串
6. `PRINT *` — 空行
7. `PRINT 20` — FORMAT 标签 + 3H Hollerith
8. `PRINT '(i2,i3)', (i*3,i=3,4)` — 隐含 DO

转换后 C++ 编译失败，有两个错误：

```
error: 'DYNFMT' was not declared in this scope
error: conversion from '<brace-enclosed initializer list>' to 'f2c::fstring<4>' is ambiguous
```

## 根因分析

### 问题 1：PRINT 格式中的 CHAR 函数调用使用错误调用约定

`codegen/generator.py` 的 `_emit_io()` 方法中，处理 PRINT 格式表达式为 `FunctionCall` 的分支（行 7886-7898），手动构建了函数调用：

```python
fn = fmt_expr.get("name", fmt_var)
fn_args = fmt_expr.get("args", [])
arg_strs = [self._expr_str(a) for a in fn_args]
self._tmp_counter += 1
tmp = f"_f2c_fmt_{self._tmp_counter}"
self._emit(f"auto {tmp} = {fn.upper()}({', '.join(arg_strs)});")
```

生成的代码为 `auto _f2c_fmt_1 = DYNFMT(i);`，但 `dynfmt` 是一个 CHARACTER*4 返回值的函数，其 ABI 入口为 `void dynfmt_(void* _result, size_t _result_len, void* _p_i)`（通过隐藏结果缓冲区传递），而不是一个返回值的普通函数。

### 问题 2：`fstring<N> x = {0}` 构造歧义

`f2c::fstring<N>` 有 `fstring(const char*)` 和 `fstring(char)` 两个构造函数，`{0}` 可以匹配两者（0 既是空指针常量又是 `char` 空字符），导致歧义编译错误。

代码生成器中有 4 处使用 `= {{0}}`：
- `_emit_entry_body()` — 函数入口 body（行 3753）
- 普通函数生成（行 5048）
- ENTRY 子程序生成（行 5357）
- CHAR 返回类型临时变量（行 9652）

### 问题 3：`_c_type()` 无法处理 `CHARACTER*N` 返回类型

`_c_type()` 方法在映射 Fortran 类型到 C++ 类型时，使用 `FORTRAN_TO_C_TYPE` 字典精确查找。字典中只有 `"CHARACTER": "char"` 条目，没有 `"CHARACTER*4"` 条目。因此 `_c_type("CHARACTER*4")` 返回默认值 `"f2c_real"`，导致 `_func_ret_types["dynfmt"] = "f2c_real"`，后续判断 CHARACTER 返回类型失败，函数调用未使用隐藏结果缓冲区 ABI 约定。

## 修改方案

### 1. `deepf2c/codegen/generator.py` — PRINT 格式函数调用

将 `_emit_io()` 中 FunctionCall 格式表达式分支替换为使用 `_expr_str()` 方法：

```python
# BEFORE:
fn = fmt_expr.get("name", fmt_var)
fn_args = fmt_expr.get("args", [])
arg_strs = [self._expr_str(a) for a in fn_args]
...
self._emit(f"auto {tmp} = {fn.upper()}({', '.join(arg_strs)});")

# AFTER:
fn_result = self._expr_str(fmt_expr)
items_str = _print_items_str(items)
if items_str:
    self._emit(f'f2c::write(6, {fn_result}.data()), {items_str};')
else:
    self._emit(f'f2c::write(6, {fn_result}.data());')
```

`_expr_str()` 已经能正确处理 CHARACTER 返回值的 ABI 函数调用（生成隐藏缓冲区临时变量并调用 void 返回的 ABI 入口）。修改后生成：

```cpp
f2c::fstring<4> _f2c_ret_1 = {};
dynfmt_(&_f2c_ret_1, sizeof(_f2c_ret_1), &_f2c_tmp_0);
f2c::write(6, _f2c_ret_1.data()), (i + 8);
```

### 2. `deepf2c/codegen/generator.py` — fstring `{0}` → `{}`

将 4 处 `= {{0}}` 改为 `= {{}}`（空的大括号调用默认构造函数，对所有数值类型和 fstring 都安全）：

| 行号（原） | 位置 |
|-----------|------|
| 3753 | `_emit_entry_body()` |
| 5048 | 函数入口 result decl |
| 5357 | ENTRY 子程序 result decl |
| 9652 | CHAR 返回临时变量 |

### 3. `deepf2c/codegen/generator.py` — `_c_type()` 增加 CHARACTER*N 支持

在 `_c_type()` 方法中，在 CHARACTER 类型处理前增加正则匹配 `CHARACTER*N`：

```python
if fort_type.upper().startswith("CHARACTER"):
    import re
    m = re.match(r'CHARACTER\*(\d+)', fort_type.upper())
    if m:
        return f"f2c::fstring<{m.group(1)}>"
    return FORTRAN_TO_C_TYPE.get("CHARACTER", "char")
```

## 影响范围

- **新增 PASS**: `print` 从 ❌ C++编译失败 → ✅ PASS
- **无回归**: 所有已有 PASS 测试不受影响（`_c_type` 的 CHARACTER*N 分支只触发原路径返回 `"f2c_real"` 时会有差异的用例；`{}` 初始化和数值 `{0}` 效果相同）
- **覆盖增强**: 隐式 `CHARACTER*N` 返回类型的函数现在能被 `_func_ret_types` 正确识别，后续类似场景的格式字符串函数调用也会自动使用正确的 ABI 调用约定
