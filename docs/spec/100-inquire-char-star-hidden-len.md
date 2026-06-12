# INQUIRE 语句支持及 CHARACTER\*(\*) 隐藏长度参数修复

## 问题描述

`test/inquire.f` 转换后 C++ 编译失败，有两个独立问题：

1. **CHARACTER\*(\*) 函数定义缺少隐藏长度参数** — `_emit_function` 生成 ABI 入口函数时，对于 `CHARACTER*(*)` 假定位长度的形参未添加 `f2c_integer _f2c_len_*` 隐藏长度参数，且类型转换使用了错误的 `f2c::fstring<1>` 而不是 `f2c::fstring_view`。

2. **CHARACTER\*(\*) 函数调用缺少隐藏长度实参** — `_expr_str` 中"已知函数"(known_func)代码路径未像"非已知函数"路径那样检查 `_char_star_params` 并传递隐藏长度实参。导致调用 `istring_tail(cvar)` 时只传递了 `&cvar` 而遗漏了 `cvar.capacity()`。

## 修复方法

### fix 1: `generator.py` — `_emit_function`

- 在构造 `abi_param_strs` 之前新增参数信息预扫描，收集 `CHARACTER` 形参的 `char_len`
- 对 `char_len <= 0` 的形参添加 `f2c_integer _f2c_len_*` 到 `abi_param_strs`
- 对 `char_len <= 0` 的形参使用 `f2c::fstring_view` 进行类型转换，而非强制 `f2c::fstring<1>`

### fix 2: `generator.py` — `_expr_str` 中 known_func 代码路径

- 在已知函数调用路径(行 9519-9551)中添加 `hidden_len_args` 和 `char_star_indices` 检查
- 对 `CHARACTER*(*)` 参数调用 `var.capacity()` 作为隐藏长度实参传递

## 修改文件

- `deepf2c/codegen/generator.py` — `_emit_function` 方法中的 ABI 签名构造和类型转换逻辑；`_expr_str` 中的已知函数调用参数生成逻辑

## 影响状态

- `test/inquire.f` — 从 `❌ C++编译失败` → `✅ 已完成 (PASS)`
- 无回归 — `character_function`, `character_function_2`, `pass_character` 等关联用例仍然 PASS
