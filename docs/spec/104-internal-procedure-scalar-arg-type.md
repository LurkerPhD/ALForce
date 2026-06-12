# internal_procedure.f90: 函数调用标量参数临时变量类型错误

## 问题描述

`test/internal_procedure.f90` 在 C++ 编译阶段通过，但输出比较阶段 **DIFF**。Fortran 输出 `5.00`（`hypotenuse(3.0, 4.0)` 的结果），但 C++ 输出 `0.00`。

## 根因分析

`codegen/generator.py` 的 `_get_arg_temp_decl()` 方法负责为函数调用参数生成临时变量声明(用于 `void*` ABI 约定)。对于非字面量、非数组标识符的参数，代码落入默认分支：

```python
# Default: use f2c_integer for non-literal expressions
expr_str = self._expr_str(arg_node)
return f"f2c_integer {tmp_name} = {expr_str};", f"&{tmp_name}"
```

对于 `write(6, '(f6.2)') hypotenuse(x, y)`，参数 `x` 和 `y` 是 `real` 类型的标量变量。临时变量被生成为 `f2c_integer` 类型（硬编码），导致 `f2c_real` 值被截断为整数 0。`hypotenuse_()` 函数内部将 `void*` 转换为 `f2c_real&` 时读到错误的值（0.0），最终输出 `0.00`。

## 修复方案

在 `_get_arg_temp_decl()` 中，对标量 `Identifier` 节点添加类型查找逻辑：

```python
# Scalar identifier: use declared type from current scope
vtype = self._local_var_types.get(aname, "")
if not vtype:
    first = aname[0].lower() if aname else ''
    vtype = "f2c_integer" if first in 'ijklmn' else "f2c_real"
expr_str = self._expr_str(arg_node)
return f"{vtype} {tmp_name} = {expr_str};", f"&{tmp_name}"
```

优先从 `self._local_var_types`（当前作用域的变量类型映射表）查找标量变量的 C++ 类型，回退到 Fortran 隐式类型规则（I-N → `f2c_integer`，其他 → `f2c_real`）。

## 文件变更

| 文件 | 变更 |
|------|------|
| `deepf2c/codegen/generator.py` | `_get_arg_temp_decl()` 中为标量 `Identifier` 添加类型查找，替代硬编码的 `f2c_integer` |

## 影响范围

- ✅ `internal_procedure` — PASS

## 状态

**PASS** — 生成代码正确，Fortran/C++ 输出一致。
