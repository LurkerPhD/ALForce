# Fix: character_function_3 — CHARACTER*1 function result substring assignment codegen

## 问题描述

`test/character_function_3.f` 在 `PROGRESS.md` 中被标记为未处理。

该测试包含一个返回 `CHARACTER*1` 的函数，内部对函数名进行子串赋值 `fun(1:1) = 'y'`：

```fortran
function fun(num)
character fun*1
fun = 'x'
if (num .eq. 1) fun(1:1) = 'y'
end

program prog
write(6, *) fun(1)
end
```

## 问题分析

### 1. 代码生成问题

生成的 C++ 代码中，`fun(1:1) = 'y'` 被作为 `ArrayRef` 子串赋值处理。由于函数名 `fun` 在函数体中被声明为 `character fun*1`，它被加入 `_char_vars` 集合。代码生成器在 `_emit_assignment` 中检测到 `ArrayRef` target 在 `_char_vars` 中后，发出 `fun.write_substr(1, 1, "y", 1)`。

但函数内部的 `fun` 并非一个独立变量——它是函数返回值变量。对于 `CHARACTER*1` 函数，返回值类型为 `char`，存储到 `_result_val` 中。不存在名为 `fun` 的 `f2c_string` 变量，因此编译失败。

### 2. Fortran 参考编译器限制

ifort 编译该测试时，主程序 `prog` 没有声明 `character fun*1`，导致调用 `fun(1)` 时 ifort 不知道 `fun` 返回 CHARACTER 类型，无法正确传递隐藏的字符结果缓冲区参数，运行时产生 SIGSEGV 崩溃。

gfortran 则直接编译失败：`Error: Return type mismatch of function 'fun' at (1) (REAL(8)/CHARACTER(1))`。

## 修改方案

在 `deepf2c/codegen/generator.py` 的 `_emit_assignment` 方法中（约第 6895 行），处理 `ArrayRef` 子串赋值时增加对函数返回值变量的判断：

1. 检查 `ArrayRef` 的 name 是否等于当前函数名（`self.current_function`）或 result_name
2. 如果是，再检查返回值类型：
   - `"char"`（CHARACTER*1）：直接赋值 `_result_val = val`（`fun(1:1)` 等价于整个字符串）
   - `f2c::string<N>`（CHARACTER*N）：使用 `_result_val.write_substr(lo, hi, val)` 
3. 常规变量（非函数返回值）保持原有逻辑

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/codegen/generator.py:6895-6916` | 在 `_emit_assignment` 的字符串子串赋值路径中，新增函数返回值变量重定向逻辑 |

## 验证

**C++ 构建**: ✅ 通过
**C++ 输出**: ` y` （正确的 Fortran 风格列表导向输出）

**ifort Fortran 参考二进制**: ⚠ 运行时 SIGSEGV 崩溃
- 原因：主程序未声明 `character fun*1`，ifort 接口不匹配导致崩溃
- 这是 ifort 编译器的限制，不是转换程序的问题
- 此测试无法通过标准的 diff 验证

## 影响状态

- `character_function_3`: 代码生成修正完成，但无法通过 diff 验证（ifort 参考二进制崩溃）
