# 修复 `external_arg_layers` — 多层传递的外部子例程参数

## 问题描述

`test/external_arg_layers.f` 测试了多层传递的外部子例程参数：
- 主程序 `prog` 调用 `sub(3, exch_imp)`，`exch_imp` 声明为 `external`
- `sub` 接收参数 `exch`（也是外部子例程），将其转发给 `sub2`
- `sub2` 通过参数 `exch` 直接调用外部子例程

C++ 生成失败，错误：
```
error: '_f2c_tmp_0' was not declared in this scope
```

## 根因分析

代码生成器 (`codegen/generator.py`) 对外部函数参数的检测和处理存在三个问题：

### 问题 1：EXTERNAL 声明未用于参数检测

在 `emit_subroutine()` 中，只有**直接在函数体内被调用**的参数才会被识别为外部函数参数（通过 `_collect_func_call_names` 检查 `FunctionCall`/`Call` 节点）。但 `sub` 子例程中的 `exch` 参数：

```fortran
subroutine sub(num, exch)
  implicit none
  integer num
  external exch      ! ← exch 被声明为 external
  call sub2(num, exch)  ! ← exch 没有直接被调用，只是转发
end
```

`exch` 没有被直接调用，所以 `_collect_func_call_names()` 不会包含 `exch`，导致它被当作普通实数变量处理，生成错误的 `f2c_real& exch = *static_cast<f2c_real*>(_p_exch);`。

### 问题 2：子例程回调的返回类型错误

在 `sub2` 中，`exch` 是通过 `Call` 节点调用的子例程，但返回类型推导为 `f2c_real`（隐式类型规则），导致生成 `reinterpret_cast<f2c_real (*)(void*)>(_p_exch)(...)`，而正确的类型应该是 `void (*)(void*)`。

### 问题 3：临时变量声明未发出

在 `_emit_call()` 和 `_emit_function_call()` 中，对于外部函数参数的回调调用路径，`_get_arg_temp_decl()` 返回 `(decl, addr)` 元组，但代码只用 `_` 丢弃了声明部分，导致临时变量使用前未声明。

## 修改方案

### 修改 1：通过 EXTERNAL 声明识别外部参数

在 `emit_subroutine()` 的`检测外部函数参数`阶段，除了检查函数体中的 `FunctionCall`/`Call` 节点外，额外扫描 `Declaration` 节点的 `var_type == "EXTERNAL"`，将匹配的参数名加入 `external_param_names`。

```python
# 新增：扫描 EXTERNAL 声明
for stmt in (sub.get("body", []) if isinstance(sub.get("body", []), list) else []):
    if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration" and stmt.get("var_type") == "EXTERNAL":
        for v in (stmt.get("variables", []) if isinstance(stmt.get("variables", []), list) else []):
            vname = v.get("name", "").lower() if isinstance(v, dict) else ""
            if vname:
                external_param_names.add(vname)
```

### 修改 2：根据调用类型确定返回类型

在 `_scan_func_args` 闭包函数中增加 `is_subroutine_only` 标记：如果所有对该外部参数的调用都是 `Call` 类型（子例程调用），则返回类型固定为 `void`；如果存在 `FunctionCall` 类型（函数调用），则使用类型声明。

```python
is_subroutine_only = True
def _scan_func_args(stmts):
    nonlocal n_args, is_subroutine_only
    ...
    if s.get("__type__") in ("FunctionCall", "Call") and ...:
        ...
        if s.get("__type__") == "FunctionCall":
            is_subroutine_only = False
    ...

# 确定返回类型
if is_subroutine_only:
    ef_ret_type = "void"
elif pname_low in param_types:
    ...
```

### 修改 3：发出临时变量声明

将 `_emit_call()` 和 `_emit_function_call()` 中的：
```python
_, addr = self._get_arg_temp_decl(a)
```
改为：
```python
decl, addr = self._get_arg_temp_decl(a)
if decl:
    self._emit(decl)
```

## 影响范围

仅修改 `deepf2c/codegen/generator.py`：
- `emit_subroutine()` 中的外部参数检测逻辑
- `_emit_call()` 中的临时变量声明发出
- `_emit_function_call()` 中的临时变量声明发出

## 测试结果

```
external_arg_layers ... PASS
```

生成的 C++ 代码正确：

```cpp
void F2C_ABI_PROC(sub)(void* _p_num, void* _p_exch) {
    f2c_integer& num = *static_cast<f2c_integer*>(_p_num);
    // _p_exch 正确保持为 void* 转发（外部回调参数）
    F2C_ABI_PROC(sub2)(&num, _p_exch);
}

void F2C_ABI_PROC(sub2)(void* _p_num, void* _p_exch) {
    f2c_integer& num = *static_cast<f2c_integer*>(_p_num);
    f2c_integer _f2c_tmp_0 = num;
    reinterpret_cast<void (*)(void*)>(_p_exch)(&_f2c_tmp_0);
}
```

## 关联案例

类似的 external 参数传递案例（`external_arg_non_const`, `external_arg_pass_call`, `external_arg_simple`, `external_arg_subroutine` 等）可能受相同改动影响，需单独测试验证。
