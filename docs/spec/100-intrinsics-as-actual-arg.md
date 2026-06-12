# `intrinsics_as_actual_arg` — 修复: 将字符串型内嵌函数调用作为实参传入 CHARACTER*(*) 形参时 temp 变量类型错误

## 问题描述

`test/intrinsics_as_actual_arg.f` 中，`call bar(trim(c))` 将 `TRIM` 内嵌函数的返回值作为实参传递给 `bar` 子程序，而 `bar` 的形参为 `CHARACTER*(*)`。原先生成的 C++ 代码为：

```cpp
f2c_integer _f2c_arg_2 = c.trim();
BAR(&_f2c_arg_2);
```

编译时报错：`error: invalid user-defined conversion from 'f2c::fstring<10>' to 'f2c_integer'` — `TRIM` 返回的是 `fstring<N>` 类型，不能直接赋给 `f2c_integer`。

## 修改内容

### `deepf2c/codegen/generator.py`

`_emit_call` 方法中处理 `FunctionCall` 作为实参的代码路径（约第 4193–4208 行），原先对所有非数组下标的内嵌函数调用都生成 `f2c_integer` 临时变量：

```python
pre_lines.append(f"f2c_integer {tmp_name} = {expr_str};")
```

修改为：当被调用子程序在该位置期望 `CHARACTER*(*)` 形参时（通过 `char_star_param_indices` 判定），先生成一个 `auto` 临时变量保存内嵌函数返回值（如 `fstring<N>`），再通过 `.data()` 和 `.len_trim()` 构造 `std::string` 临时变量用于 ABI 传参：

```python
if a_idx in char_star_param_indices:
    str_tmp = f"_f2c_str_{self._tmp_counter}"
    pre_lines.append(f"auto {str_tmp} = {expr_str};")
    pre_lines.append(f"std::string {tmp_name}({str_tmp}.data(), {str_tmp}.len_trim());")
else:
    pre_lines.append(f"f2c_integer {tmp_name} = {expr_str};")
```

生成的正确 C++ 代码：

```cpp
auto _f2c_str_2 = c.trim();
std::string _f2c_arg_2(_f2c_str_2.data(), _f2c_str_2.len_trim());
BAR(&_f2c_arg_2);
```

## 影响范围

| 影响 | 说明 |
|------|------|
| 新增 PASS | `intrinsics_as_actual_arg` |
| 回归风险 | 低 — 仅当内嵌函数（如 `TRIM`）的返回值作为实参传入 `CHARACTER*(*)` 形参时触发新路径；其他情况仍走原有 `f2c_integer` 路径 |
