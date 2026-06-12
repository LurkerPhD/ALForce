# generic_interface: Generic INTERFACE (function/subroutine overloading) in MODULE

## 问题描述

测试用例 `test/generic_interface.f90` 之前标记为 C++ 编译失败（build）。Fortran 代码使用 MODULE 内的 GENERIC INTERFACE 实现函数/子程序重载：

```fortran
module generic_mod
  implicit none

  interface swap
    module procedure swap_int
    module procedure swap_real
  end interface

  interface max_value
    module procedure max_int
    module procedure max_real
  end interface
  ...
end module generic_mod
```

生成的 C++ 代码中，GENERIC 接口 `max_value` 的函数调用未正确解析为具体过程，而是错误地生成了不存在的 `F2C_ABI_PROC(max_value)` 调用，导致 C++ 编译失败。

## 原因分析

代码生成器 `generator.py` 已为子程序调用（`_emit_call`）实现了 GENERIC 接口解析，`call swap(ia, ib)` 能正确解析为 `F2C_ABI_MODULE(generic_mod, swap_int)`。但函数调用在表达式中使用时（如 `max_value(7, 42)` 作为 `write` 的输出项）走的是 `_expr_str` 路径，该路径**没有** GENERIC 接口解析逻辑。

此外，`_resolve_generic_call` 方法中的类型匹配存在两个问题：
1. 只处理 `Identifier` 类型的实参（通过 `_local_var_types` 查找类型），未处理 `Literal` 类型的实参（如 `7`、`42`、`3.14`）
2. 对于模块内含的 `Function` 类型子程序，未注册其参数信息到 `_subroutine_params` 和 `_subroutine_decl_types`，导致类型匹配始终失败

## 修改内容

### 1. `deepf2c/codegen/generator.py`: 重构成 `_resolve_generic_call`

将原来的单一方法拆分为三个方法，提高代码复用性：

- **`_resolve_generic_arg_types(self, args) -> list`** — 新增，确定实参的 C++ 类型。支持 `Identifier`（查 `_local_var_types`）和 `Literal`（根据 `lit_type` 映射为 `f2c_integer`、`f2c_real` 等）
- **`_match_generic_procedure(self, specific_procs, args, arg_types) -> str | None`** — 新增，根据实参类型列表匹配具体过程名，返回匹配的过程名或 None
- **`_resolve_generic_call(self, stmt, specific_procs) -> bool`** — 重构，复用上述两个方法

### 2. `deepf2c/codegen/generator.py`: 注册 MODULE-contained Function 的参数类型

在 `generate()` 方法的 `elif stype == "Function":` 分支中（处理 MODULE 内包含的 Function），添加参数信息注册：

```python
self._subroutine_params[sname.lower()] = fparams
# 并从 body declarations 中提取参数类型注册到 _subroutine_decl_types
```

此前只有 `Subroutine` 类型做了注册，`Function` 类型的注册缺失导致 GENERIC 接口无法匹配函数类型的重载。

### 3. `deepf2c/codegen/generator.py`: 在 `_expr_str` 中添加 GENERIC 接口解析

在 `_expr_str` 的 FunctionCall 处理分支中，检测到函数名在 `_interface_map` 中时，调用 `_resolve_generic_arg_types` 和 `_match_generic_procedure` 解析具体过程名，并用解析后的名称替换原 generic 名称进行后续 ABI 名称生成。

## 生成代码效果

原始 Fortran：
```fortran
write(6, '(i3)') max_value(7, 42)
write(6, '(f4.1)') max_value(3.14, 2.71)
```

修改前生成：
```cpp
f2c_integer _f2c_tmp_0 = 7;
f2c_integer _f2c_tmp_1 = 42;
f2c::write(6, "(i3)"), F2C_ABI_PROC(max_value)(&_f2c_tmp_0, &_f2c_tmp_1);
```

修改后生成：
```cpp
f2c_integer _f2c_tmp_0 = 7;
f2c_integer _f2c_tmp_1 = 42;
f2c::write(6, "(i3)"), F2C_ABI_MODULE(generic_mod, max_int)(&_f2c_tmp_0, &_f2c_tmp_1);
f2c_real _f2c_tmp_2 = 3.14;
f2c_real _f2c_tmp_3 = 2.71;
f2c::write(6, "(f4.1)"), F2C_ABI_MODULE(generic_mod, max_real)(&_f2c_tmp_2, &_f2c_tmp_3);
```

## 影响范围

- 仅涉及 `deepf2c/codegen/generator.py`
- 修复了 MODULE 内 GENERIC INTERFACE 的函数重载解析
- 对子程序重载（已有 `_emit_call` 的支持）无影响
- 对已有 PASS 测试无回归

## 状态

- ✅ `generic_interface` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
