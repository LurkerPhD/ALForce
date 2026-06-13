# fix: char-comma-substring — DEC 风格逗号分隔子串语法支持

## 问题描述

`test/char2function.f` 使用非标准 DEC 扩展逗号语法表示字符子串，即 `chrx(2,4)` 等价于标准写法 `chrx(2:4)`：

```fortran
program main
Character*4 chrx,mkc2!两个数组互相赋值 调用到函数了
mkc2(1:4)=chrx(2,4)
end
```

但解析器将 `chrx(2,4)` 错误识别为函数调用（`FunctionCall`），代码生成器生成了：

```cpp
mkc2.write_substr(1, 4, F2C_ABI_PROC(chrx)(&_f2c_tmp_0, &_f2c_tmp_1));
```

这导致 C++ 编译失败（函数 `chrx` 未定义）。

## 修改方案

在 `deepf2c/codegen/generator.py` 的 `_expr_str` 方法中，在处理 `FunctionCall` 节点时，增加对 DEC 风格逗号子串的检测：**如果 FunctionCall 的名称指向一个标量 CHARACTER 变量（在 `_char_vars` 中、无数组维度、恰好 2 个参数），则将两个参数解释为子串起止位置，生成 `.substr(start, end)` 调用而不是函数调用。**

这是因为：
1. Fortran 中逗号分隔的子串语法是 DEC/VAX 扩展
2. 当名称声明为 CHARACTER 变量且不是函数时，`(2,4)` 只能是子串引用
3. 标量 CHARACTER 变量没有数组下标的概念，所以两个参数只能是子串起止

### 修改文件

| 文件 | 变更说明 |
|------|--------- |
| `deepf2c/codegen/generator.py` | 在 `_expr_str` 的 FunctionCall 分支中增加逗号子串检测，在识别为未知函数前拦截 |

### 变更位置

在代码生成器 `_expr_str` 方法的 FunctionCall 处理分支中（约第 10699 行，已知内部函数处理完后、`known_func` 判断前），插入以下逻辑：

```python
# DEC-style comma substring: CHARACTER_VAR(start, end) → CHARACTER_VAR.substr(start, end)
if (name in getattr(self, "_char_vars", set())
        and not self._get_var_dim(name)
        and len(args) == 2):
    return f"{name}.substr({arg_strs[0]}, {arg_strs[1]})"
```

### 生成的 C++ 代码

修正后的生成代码：

```cpp
mkc2.write_substr(1, 4, chrx.substr(2, 4));
```

### 验证

- 修正后的 C++ 代码可以正常编译和运行
- 已有测试（`character_assign_star1`、`character_func`）未受影响，仍 PASS
- `char2function` 本身因 Fortran 源码使用非标准语法，gfortran/ifort 均无法编译，已在黑名单中标记

## 风险

- 仅当 FunctionCall 名称在 `_char_vars` 中（已声明为 CHARACTER）、无数组维度、且恰好 2 个参数时触发
- 对于真正的 CHARACTER 返回值的函数调用（名称不在 `_char_vars` 中），不受影响
- 对于 CHARACTER 数组变量（有数组维度），不受影响
