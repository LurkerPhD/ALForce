# 外部函数临时变量类型修复

## 问题描述

当 EXTERNAL INTEGER 函数的返回值被作为参数传递给另一个外部函数时，deepf2c 为
返回值创建的临时变量使用了隐式类型推导（REAL），而非 Fortran 源码中声明的 INTEGER
类型。

例如，在 `BTSTRP` 子程序中：
```fortran
EXTERNAL COMPLF
INTEGER COMPLF
EXTERNAL RSHIFT
INTEGER RSHIFT
...
MASK3 = RSHIFT(COMPLF(0), 1)
```

生成的 C++ 代码为：
```cpp
f2c_real _f2c_tmp_20; _f2c_tmp_20 = F2C_ABI_PROC(complf)(&_f2c_tmp_21);
mask3 = F2C_ABI_PROC(rshift)(&_f2c_tmp_20, &_f2c_tmp_22);
```

`_f2c_tmp_20` 应为 `f2c_integer` 而非 `f2c_real`，因为 `COMPLF` 被声明为 `INTEGER`。

## 原因分析

代码生成器中 `_get_arg_temp_decl` 方法确定函数返回类型的顺序为：
1. 检查 `_global_func_ret_types`（跨文件函数定义）——外部函数不在其中
2. 回退到 Fortran 隐式类型规则（首字母 I-N → INTEGER，其余 → REAL）

它跳过了 `_unit_var_types`（当前单元中 Fortran 声明收集的类型信息），
该字典在 `_emit_subroutine` 中由类型声明构建，包含了 `COMPLF → f2c_integer`。

## 修改

### `src/codegen/generator.py`

1. **`_get_arg_temp_decl`**: 在回退到隐式类型之前（第 3 步），添加对 `_unit_var_types`
   和 `_local_var_types` 的检查。
2. **`_emit_program`**: 添加 `_unit_var_types` 构建逻辑（已存在于 `_emit_subroutine` 中）。
3. **`_emit_function`**: 添加 `_unit_var_types` 构建逻辑（已存在于 `_emit_subroutine` 中）。

## 新增测试

- `tests/ext_func_temp_type/` — 多文件测试用例，验证 EXTERNAL INTEGER 函数返回值
  作为参数传递时临时变量类型正确。
