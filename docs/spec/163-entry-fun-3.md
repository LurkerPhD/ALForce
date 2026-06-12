# `entry_fun_3`: ENTRY 点在 FUNCTION 中的完整支持

## 问题描述

`test/entry_fun_3.f` 是一个包含多个 ENTRY 点的函数测试：
- `method_add` (integer function) 包含 5 个 ENTRY 点
- 部分 ENTRY 返回类型与父函数不同（`method_return` 声明为 REAL，父函数为 INTEGER）
- 部分 ENTRY 参数为 `CHARACTER*(*)`（`print_str(str)`）
- 部分 ENTRY 体引用父函数声明的局部变量（`method_compart_largest` 引用 `temp_a`）

此前该测试标记为 `convert失败`，实际是 C++ 编译失败，两个根本错误：
1. `temp_a` 在 entry 函数 `method_compart_largest_` 中未声明（该变量在父函数中声明）
2. `print_str` 的 CHARACTER*(*) 参数类型解析错误：生成 `char _f2c_tmp_8 = pstr` 导致类型不匹配

## 修改方案

### 1. 修正 `_local_var_types` 中 CHARACTER 变量的类型

**文件**: `deepf2c/codegen/generator.py` → `_emit_declaration()`

CHARACTER 变量在 `_emit_declaration` 中正确生成为 `f2c::fstring<N>`，但 `_local_var_types` 记录的却是 `"char"`（来自 `_c_type("CHARACTER")` 的默认映射）。导致调用处创建 temp 变量时使用 `char` 类型。

**修改**: 在 CHARACTER 代码块的 `continue` 前添加：
```python
self._local_var_types[vname] = f"f2c::fstring<{effective_char_len}>"
```

### 2. 修正 `_get_arg_temp_decl` 对 fstring 类型的处理

**文件**: `deepf2c/codegen/generator.py` → `_get_arg_temp_decl()`

对于 `f2c::fstring<N>` 类型的变量作为函数参数时，不应创建 temp 变量（temp 会截断 fstring 类型），应直接传递 `&varname`。

**修改**: 在 Identifier 分支中检测 `vtype.startswith("f2c::fstring")` 时直接返回 `("", f"&{_safe_ident(aname)}")`。

### 3. 修正 `_emit_function_body_entries` 中 entry 参数类型解析

**文件**: `deepf2c/codegen/generator.py` → `_emit_function_body_entries()`

原代码使用 `_get_implicit_type()` 确定 entry 参数类型，忽略父函数中显式类型声明。需要：
- 预先扫描父函数的 Declaration 节点，构建类型映射
- 对 CHARACTER*(*) 参数，添加 hidden length 参数并使用 `fstring_view`
- 将 entry 参数类型注册到 `_local_var_types`

### 4. 修正 entry 函数中父函数局部变量的继承

**文件**: `deepf2c/codegen/generator.py` → `_emit_function_body_entries()`

entry 体引用的父函数局部变量（如 `temp_a`）需要被正确声明。修改隐式变量收集逻辑：
- 优先从父函数显式类型获取变量类型（而非隐式规则）
- 始终为隐式变量生成声明（即使首次使用是写入而非读取）
- 将 entry 名本身加入 skip 集（避免与 `_result_val` 冲突）

### 5. 修正 entry 函数的返回类型

**文件**: `deepf2c/codegen/generator.py` → `_emit_function_body_entries()`

每个 ENTRY 点可能有自己的返回类型（通过父函数中对 entry 名称的类型声明确定）。例如：
- `method_return` 在父函数中声明为 `real`，应返回 `f2c_real`
- `print_str` 在父函数中声明为 `real`，应返回 `f2c_real`
- `just_print` 声明为 `integer`，应返回 `f2c_integer`

### 6. 修正函数调用处 CHARACTER*(*) 参数的 hidden length 传递

**文件**: `deepf2c/codegen/generator.py` → `_expr_str()` 中 FunctionCall 处理

在表达式中调用带 CHARACTER*(*) 参数的 entry 时，需要传递 hidden length 参数（如 `pstr.capacity()`）。添加到 `_char_star_params` 注册和调用参数生成逻辑。

### 7. 修正前向声明和头文件中的 entry 返回类型

**文件**: `deepf2c/codegen/generator.py`
- `.cpp` 前向声明（`generate()` 方法）
- 头文件 entry 声明（`_generate_header()` 方法）

确保前向声明和头文件使用与 entry 定义一致的返回类型和 hidden length 参数。

## 影响范围

- 仅影响 `entry_fun_3.f` 测试案例
- 不修改 `run_blacklist.json`
- 不修改 runtime 库

## 回归检查

运行 `python3 run.py --int8 --real8 --clean entry_fun_3` 通过，输出与 Fortran 一致。

## 状态

- `entry_fun_3`: ❌ convert失败 → ✅ PASS
- 无回归：其他 ENTRY 相关案例保持原有状态
