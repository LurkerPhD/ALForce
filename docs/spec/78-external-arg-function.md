# `external_arg_function.f` 外部函数参数（回调）支持

## 问题描述

`test/external_arg_function.f` 包含一个 Fortran 函数作为回调参数传递并调用的模式：

```fortran
integer function fun(num)
  write(6, *) num
  fun = 10 + num
  return
end

subroutine sub1(func)
  external func
  integer func
  integer i
  save
  i = func(i)
  write(6, *) i
  return
end

program prog
  external fun
  integer fun
  i = fun(1)
  call sub1(fun)
  call sub2(fun)
end
```

生成的 C++ 代码存在三个问题：

1. **sub1/sub2 内部**: `func(i)` 被生成为 `func_(&_f2c_tmp_0)`，试图调用名为 `func_` 的函数，而非通过函数指针调用。
2. **sub1/sub2 参数**: `func` 被当作 `f2c_integer` 标量变量处理（`f2c_integer& func = *static_cast<f2c_integer*>(_p_func)`），但实际存储的是函数地址。
3. **主程序传参**: `call sub1(fun)` 被生成为 `SUB1(&fun)`，但 `fun` 是函数名而非变量，无法取地址。

## 修复方法

修改 `deepf2c/codegen/generator.py`，共涉及 8 处改动：

### 1. 新增辅助方法和实例变量（`__init__` + `_collect_func_call_names`）

```python
self._external_func_params: dict[str, dict] = {}
self._current_func_call_names: set = set()
```

新增 `_collect_func_call_names(body)` 方法，递归扫描 AST body 收集所有 `FunctionCall` 的目标名称。

### 2. `_emit_subroutine` — 检测外部函数参数

扫描 body 中的 `FunctionCall` 节点，判断其名称是否匹配当前子例程的参数名。若匹配，则该参数为外部函数参数：
- 跳过 `void*` → 类型引用的 cast 生成（`_p_func` 存储的是函数指针，不是数据）
- 将参数信息存入 `self._external_func_params`，包含 `void_ptr`、`ret_type`、`n_args`
- **返回值类型检测**：`ef_ret_type` 不再硬编码为 `"void"`，而是从参数声明中检测（如 `integer func` → `f2c_integer`）

### 3. `_emit_program` / `_emit_function` — 收集当前作用域函数调用名称

在 `_emit_program` 和 `_emit_function` 开头设置 `self._current_func_call_names`，用于在传参时判断标识符是否为函数。

### 4. `_expr_str` / `_emit_function_call` — 外部函数调用生成

当 `FunctionCall` 的名称匹配当前作用域的外部函数参数时，通过函数指针调用：

```cpp
// 修改前
i = func_(&_f2c_tmp_0);

// 修改后
i = reinterpret_cast<f2c_integer (*)(void*)>(_p_func)(&_f2c_tmp_0);
```

### 5. `_emit_call` — 函数作为参数传递（使用 ABI 名）

当 `Identifier` 参数在 `_current_func_call_names` 中时（即被作为函数调用的标识符），将其作为函数指针传递：

```cpp
// 修改前
SUB1(reinterpret_cast<void*>(FUN));  // 修改前使用了 _mangle_name → FUN（大写，无下划线后缀）
SUB1(reinterpret_cast<void*>(fun_)); // 修改后使用了 _abi_name → F2C_ABI_PROC(fun) → fun_
```

改动：将 `_mangle_name(arg_name)` 替换为 `_abi_name(arg_name)`，确保使用实际的 ABI 符号名（`fun_`），而非大写的宏名（`FUN`）。

### 6. 裸 SAVE 语句处理

`SAVE`（不带变量列表）在 AST 中只有空 `ASTNode`，无法正确识别。新增裸 SAVE 检测逻辑：扫描 body 中在最后一个 Declaration 之后、第一个可执行语句之前的 `ASTNode` 条目，视为裸 SAVE，将所有局部变量标记为 `static`。

### 7. 外部函数参数返回值类型修正

在 `_emit_subroutine` 中，外部函数参数的返回值类型从硬编码 `"void"` 改为从 `param_types` 中检测：

```python
# 修改前
ef_ret_type = "void"

# 修改后
if pname_low in param_types:
    ef_ret_type = self._c_type(param_types[pname_low])
elif pname_low in self._local_var_types:
    ef_ret_type = self._local_var_types[pname_low]
else:
    ef_ret_type = "void"
```

### 8. 避免 `.cpp` 文件中 C++ wrapper 前置声明与头文件冲突

非模块函数的 C++ wrapper 前置声明（`f2c_integer FUN(f2c_integer num)`）与头文件中的 `inline` wrapper 冲突（返回类型不一致）。跳过非模块函数的 forward declaration 生成，因为头文件已提供 inline wrapper。

## 涉及文件

- `deepf2c/codegen/generator.py` — 上述 5 处改动

## 影响

- ✅ `external_arg_function` — 从 C++编译失败转为 PASS
- `_abi_name` 在 `_emit_call` 中替代 `_mangle_name` 用于函数指针传参：仅影响 EXTERNAL 函数名或作为回调传递的函数标识符
- 跳过非模块函数的 `_func_fwd_decls`：仅影响非模块的顶层函数，头文件已有 inline wrapper
- 对其他测试无影响（改动针对特定模式，不会误触发）
