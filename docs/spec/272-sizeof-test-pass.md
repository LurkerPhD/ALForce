# Fix: `sizeof.f` test passes — SIZEOF intrinsic with scalars and arrays

## 问题描述

`test/sizeof.f` 使用 Fortran intrinsic `SIZEOF` 测量多种数据类型（标量和数组）的字节大小。此前该测试在 `PROGRESS.md` 中标记为 convert 失败，但实际转换和编译均已正常工作。

Fortran 源定义以下变量并使用 `SIZEOF`：

```fortran
integer int_var
real real_var
double precision double_var
character(len=10) char_var
logical log_var
integer int_array(10)
real real_array(5, 3)
double precision double_array(2, 2, 2)

print *, 'Size of integer: ', SIZEOF(int_var), ' bytes'
print *, 'Size of real: ', SIZEOF(real_var), ' bytes'
print *, 'Size of double precision: ', SIZEOF(double_var), ' bytes'
print *, 'Size of character(10): ', SIZEOF(char_var), ' bytes'
print *, 'Size of logical: ', SIZEOF(log_var), ' bytes'
print *, 'Size of integer array (10 elements): ', SIZEOF(int_array), ' bytes'
print *, 'Size of real array (5x3 elements): ', SIZEOF(real_array), ' bytes'
print *, 'Size of double precision array (2x2x2 elements): ', SIZEOF(double_array), ' bytes'
```

## 生成代码

生成的 C++ 代码使用 C++ `sizeof` 操作符直接查询变量：

```cpp
f2c::write(6), "Size of integer: ", sizeof(int_var), " bytes";
f2c::write(6), "Size of real: ", sizeof(real_var), " bytes";
f2c::write(6), "Size of double precision: ", sizeof(double_var), " bytes";
f2c::write(6), "Size of character(10): ", sizeof(char_var), " bytes";
f2c::write(6), "Size of logical: ", sizeof(log_var), " bytes";
f2c::write(6), "Size of integer array (10 elements): ", sizeof(int_array), " bytes";
f2c::write(6), "Size of real array (5x3 elements): ", sizeof(real_array), " bytes";
f2c::write(6), "Size of double precision array (2x2x2 elements): ", sizeof(double_array), " bytes";
```

## 工作原理

`SIZEOF` 到 `sizeof` 的映射已在 `ast_nodes.py` 的 `FORTRAN_INTRINSIC_TO_C` 中实现（spec `55-cray-pointer4-sizeof-intrinsic.md`）：

```python
"SIZEOF": "sizeof",
```

关键匹配原理：

| Fortran 类型 | C++ 类型 | 预期大小 | 说明 |
|---|---|---|---|
| `INTEGER` (int_var) | `f2c_integer` = `int64_t` | 8 | --int8 使整数宽度为 8 字节 |
| `REAL` (real_var) | `f2c_real` = `double` | 8 | --real8 使实数为 double |
| `DOUBLE PRECISION` (double_var) | `f2c_double` = `double` | 8 | --real8 下 double precision 仍为 double |
| `CHARACTER*10` (char_var) | `f2c::fstring<10>` | 10 | 固定长度字符串模板 |
| `LOGICAL` (log_var) | `f2c_logical` = `f2c_i8` | 8 | --int8 下为 8 字节 |
| `INTEGER*8 [10]` (int_array) | `f2c_integer[10]` | 80 | 数组的 `sizeof` = 元素大小 × 元素个数 |
| `REAL*8 [5][3]` (real_array) | `f2c_real[15]` | 120 | 列优先展开后 15 个元素 |
| `DOUBLE PRECISION [2][2][2]` (double_array) | `f2c_double[8]` | 64 | 8 个 double 元素 |

生成的 C++ 中，数组声明为扁平化 C 数组（如 `f2c_integer int_array[10]`），因此 `sizeof(int_array)` 直接返回所有元素的总字节数，与 Fortran `SIZEOF` 语义一致。

## 测试结果

```text
$ python3 run.py sizeof --int8 --real8 --clean

Phase 5: Run & compare (1 tests)
    [1/1] PASS sizeof
```

gfortran 下存在 DIFF：gfortran 的 `-r8` 将 `double precision` 提升为 `real*16`（16 字节），与 ifort/C++ 的 8 字节不同。这是编译器行为差异，不影响 ifort 作为参考编译器的主测试流程。

## 变更文件

无代码变更。仅更新 `PROGRESS.md` 将 `sizeof` 从 `convert失败` 移至 `已完成`。

## 测试结果

```
$ python3 run.py sizeof --int8 --real8 --clean --compare-mode live
...
  Phase                Total    PASS    DIFF    FAIL    SKIP     Time
  ────────────────── ─────── ─────── ─────── ─────── ─────── ────────
  1 Configure              1       1       0       0       0     2.2s
  2 Fortran Build          1       1       0       0       0    -1.6s
  3 Convert                1       1       0       0       0     0.3s
  4 C++ Build              1       1       0       0       0     0.9s
  5 Compare                1       1       0       0       0     0.0s
  ────────────────── ─────── ─────── ─────── ─────── ─────── ────────
  Overall                  1       1       0       0       0     1.9s
```
