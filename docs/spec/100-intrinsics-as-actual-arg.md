# `intrinsics_as_actual_arg` — 修复: 内嵌函数返回值作为 CHARACTER*(*) 实参时 temp 变量传参方式错误

## 问题描述

`test/intrinsics_as_actual_arg.f` 中，`call bar(trim(c))` 将 `TRIM` 内嵌函数的返回值（`std::string`）作为实参传递给 `bar` 子程序，而 `bar` 的形参为 `CHARACTER*(*)`。

`TRIM(c)` 已正确生成 `c.to_string()`（内部调用 `len_trim()` 去除尾部空格），但 `_emit_call` 中 FUNCTION_CALL 作为 CHARACTER*(*) 形参实参时，生成的代码为：

```cpp
auto _f2c_str_2 = c.to_string();
BAR(&_f2c_str_2, _f2c_str_2.capacity());
```

存在两个问题：
1. `&_f2c_str_2` 传递的是 `std::string` 对象的地址，而非其字符缓冲区地址
2. `_f2c_str_2.capacity()` 返回的是 `std::string` 的缓冲区容量（通常为 SSO 缓冲大小如 15），而非实际字符串长度

编译能通过，但输出不正确：`bar` 内部创建 `fstring_view` 时读取了错误的字节范围。

## 修改内容

### `deepf2c/codegen/generator.py`

`_emit_call` 方法（约第 7890–7894 行），`FunctionCall` 作为实参进入 `char_star_param_indices` 分支时：

**修改前：**
```python
len_expr = f"{str_tmp}.capacity()"
hidden_len_args.append(len_expr)
arg_strs.append(f"&{str_tmp}")
```

**修改后：**
```python
len_expr = f"{str_tmp}.size()"
hidden_len_args.append(len_expr)
arg_strs.append(f"{str_tmp}.data()")
```

生成正确的 C++ 代码：
```cpp
auto _f2c_str_2 = c.to_string();
BAR(_f2c_str_2.data(), _f2c_str_2.size());
```

### 关键点

- `TRIM` 的 codegen（`c.to_string()`）本身正确——`fstring<N>::to_string()` 内部调用 `len_trim()`，`std::string` 已去除尾部空格
- fix 只是修正了 ABI 传参：用 `.data()` 取字符缓冲区地址，用 `.size()` 取实际长度

## 影响范围

| 影响 | 说明 |
|------|------|
| 新增 PASS | `intrinsics_as_actual_arg` |
| 回归风险 | 低 — 仅当 `FunctionCall` 作为实参、且被调用子程序在对应位置期望 `CHARACTER*(*)` 时触发；其他情况不受影响 |
