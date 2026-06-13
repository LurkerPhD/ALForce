# assumed_shape_array: 隐式形状数组（assumed-shape）支持

## 问题描述

测试用 `test/assumed_shape_array.f90` 在 C++ 编译阶段失败。该用例包含三种隐式形状数组：

```fortran
module shape_mod
  implicit none
contains
  function sum_arr(a) result(s)
    real, intent(in) :: a(:)           ! 1D assumed-shape
    ...
  end function sum_arr

  subroutine print_matrix(mat)
    real, intent(in) :: mat(:,:)        ! 2D assumed-shape
    ...
  end subroutine print_matrix

  subroutine process_offset(arr)
    real, intent(inout) :: arr(0:)      ! assumed-shape with LB≠1
    ...
  end subroutine process_offset
end module shape_mod
```

## 问题分析

Fortran 隐式形状数组（assumed-shape，声明如 `a(:)`、`mat(:,:)`、`arr(0:)`）作为虚参传递时，C 侧只能得到裸指针（`void*`），丢失了数组的尺寸信息。生成的 C++ 代码存在三个层面的问题：

### 1. `f2c::size()` 无法在裸指针上调用

`f2c::size()` 的模板重载仅支持 `const T (&)[N]`（固定尺寸 C 数组），而隐式形状数组被降级为裸指针 `f2c_real*`，编译失败。

### 2. 列主序下标计算缺少步长

对于隐式形状数组，`_dim_stride_str()` 在遇到 `:` 维度时返回 `"1"`，导致列主序展开时步长丢失——`mat(i,j)` 生成 `mat[(i-1)+(j-1)]` 而非 `mat[(i-1)+(j-1)*_shape_mat_1]`，数据错位。

### 3. `_dim_stride_str()` 编辑错误导致所有显式维度返回 `"1"`

在添加隐式形状支持时，误删了 `s = str(val).lower()` 行，导致 `_dim_stride_str()` 对所有 `len(dim)==1` 的维度都 fall through 返回 `"1"`，影响了所有常规数组的下标计算。

## 修改方案

### 1. 添加隐式形状尺寸的隐藏参数

为每个带隐式形状维度的虚参，在 ABI 入口点添加 `f2c_integer _shape_<pname>_<N>` 参数：

```cpp
// Before:
void __shape_mod_MOD_print_matrix(void* _p_mat);
// After:
void __shape_mod_MOD_print_matrix(void* _p_mat,
  f2c_integer _shape_mat_1, f2c_integer _shape_mat_2);
```

修改 `_emit_function()` 和 `_emit_subroutine()` 的参数字符串组装逻辑，在构建 `abi_param_strs` / `param_strs` 之前先扫描 body 中的维度声明（`param_dims`），然后再为每个 `:` 维度添加隐藏参数。

### 2. 调用侧传递实参尺寸

- `_emit_call()`（子程序调用）：在 `all_arg_strs` 之后追加尺寸参数
- `_expr_str()` 中 `known_func` ABI 调用路径（函数调用表达式）：在 `call_args` 之后追加尺寸参数
- `_emit_function_call()`：在 `args` 末尾追加尺寸参数
- `_emit_elemental_loop()`：在 `call_arg_strs` 末尾追加尺寸参数

### 3. SIZE 内建函数替换

在 `_expr_str()` 中，当 `SIZE` 的实参是隐式形状参数时，直接返回对应的隐藏尺寸参数名（如 `_shape_a_1`），不再生成 `f2c::size()` 调用。

### 4. 列主序步长修正

修改 `_dim_stride_str()`：当维度信息中的 `hi == ":"` 或 `val == ":"` 时，查 `_assumed_shape_params` 取对应的隐藏尺寸参数名（如 `_shape_mat_1`）作为步长，使列主序下标展开正确。

### 5. `_dim_stride_str()` 编辑错误修复

恢复 `s = str(val).lower()` 行，确保常规显式维度返回正确的数字尺寸。

### 6. 头文件生成

修改 `_generate_header()` 以在 `extern "C"` 声明中包含隐藏尺寸参数。

## 涉及文件

- `deepf2c/codegen/generator.py`：核心修改，涉及 `_emit_function`、`_emit_subroutine`、`_emit_call`、`_emit_function_call`、`_expr_str`、`_dim_stride_str`、`_generate_header` 等方法
- `PROGRESS.md`：状态更新

## 影响检查

- `run.py --int8 --real8 --clean assumed_shape_array`：PASS
- C++ 输出与 ifort Fortran 输出逐字符一致
- 不影响其他测试（隐式形状数组是新增功能，不修改现有 ABI 签名的非隐式形状调用路径）
