# DATA 初始化在 FUNCTION 单元中缺失

## 问题描述

当 Fortran `FUNCTION` 单元（非 `SUBROUTINE` 或 `PROGRAM`）中的局部变量通过 `DATA` 语句初始化时，deepf2c 生成的 C++ 代码中这些变量被零初始化而非使用 `DATA` 指定的值。

### 最小复现

```fortran
integer function func()
  implicit none
  integer :: x, arr(4)
  data x / 42 /
  data arr / 1, 2, 3, 4 /
  func = x + arr(2)      ! Fortran: 42 + 2 = 44; C++: 0 + 0 = 0
end function
```

Fortran 输出：`44`
C++ 输出：`0` (DIFF)

## 根因分析

在 `src/codegen/generator.py` 的 `_emit_function()` 方法（第 7454 行）中：

1. **data_map 缺失构建**：与 `_emit_program()`、`_emit_subroutine()` 和 `_emit_contained_subprogram_as_lambda()` 不同，`_emit_function()` 没有扫描函数体中的 `DataStmt` 节点来构建 `data_map`（变量名 → DATA 初始化值）的字典。

2. **data_map 未传递**：即使构建了 `data_map`，`_emit_function()` 在调用 `_emit_declaration()` 时也没有传递 `data_map=data_map` 参数（第 7864 行），导致 `_emit_declaration` 中的 DATA 值合并逻辑没有被触发。

3. **_static_arr_inits 顺序错误**：`_static_arr_inits` 块（用于 SAVE 数组的一次性初始化）在 `_emit_function()` 中放在声明之前执行，导致由 `_emit_declaration()` 生成的 DATA 数组初始化代码从未被输出。

### 对比其他单元类型

| 单元类型 | 构建 data_map | 传递 data_map | _static_arr_inits 位置 |
|----------|:---:|:---:|:---:|
| PROGRAM | ✅ | ✅ | 声明后 |
| SUBROUTINE | ✅ | ✅ | 声明后 |
| FUNCTION | ❌ | ❌ | 声明前 ❌ |
| 内含子程序(lambda) | ✅ | ✅ | 声明后 |

## 影响范围

所有使用 `DATA` 语句初始化局部变量的 Fortran `FUNCTION` 单元都会受到影响。

具体案例：NASTRAN-95 的 `mis/ais.f` 是一个 `REAL FUNCTION`，其中 `DATA EPS / .01D0 /`, `DATA ZERO, ONE, TWO, THREE / ... /`, `DATA NAM / 4HAIS, 1H /` 等初始化值被丢失，导致除零崩溃和计算结果错误。

## 修复方案

在 `_emit_function()` 中（`src/codegen/generator.py`）：

1. 在 EQUIVALENCE 展开之后、声明处理之前，添加与 `_emit_subroutine()` 相同逻辑的 `data_map` 构建代码（扫描函数体中的 `DataStmt`）。
2. 设置 `self._current_data_map = data_map`。
3. 调用 `self._merge_equiv_data_values(data_map, common_names)`。
4. 在 `_emit_declaration()` 调用中传递 `data_map=data_map` 参数。
5. 将 `_static_arr_inits` 输出块移动到声明循环之后（与 `_emit_subroutine()` 一致）。
6. 在隐式变量声明循环中，从 `data_map` 获取 DATA 值并正确初始化（与 `_emit_subroutine()` 中的模式一致）。

### 修改的文件

- `src/codegen/generator.py` — `_emit_function()` 方法

### 新增的测试文件

- `tests/data_func.f90` — 最小复现案例

## 回归测试

| 模式 | 总计 | PASS | DIFF | FAIL | SKIP |
|:----:|:----:|:----:|:----:|:----:|:----:|
| i4 | 773 | 744 | 0 | 0 | 29 |
| i8 (--int8) | 773 | 744 | 0 | 0 | 29 |
