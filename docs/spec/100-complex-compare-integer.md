# complex_compare_integer: COMPARE with INTEGER comparison in Fortran to C++

## 问题描述

测试用例 `test/complex_compare_integer.f` 经历了两个修复阶段：

### 阶段 1：COMPLEX 与 INTEGER 的 `==`/`!=` 比较

Fortran 代码中将 COMPLEX 变量与整数字面量进行 `.EQ.` 比较：

```fortran
if(work(nrow+k1) .eq. -1234567) then
    A(IPOIN1-(N-K1)) = zero
```

在 Fortran 中，比较 COMPLEX 与 INTEGER 是合法的——将 INTEGER 视为实部为该整数、虚部为零的 COMPLEX 值。编译阶段会报错，因为 C++ 没有 `f2c_dcomplex == int` 的运算符重载。

### 阶段 2：列表导向输出中复数列宽估计过宽导致多余换行

convert 和 build 通过后，C++ 编译出的输出在 `A(12) = (0.0,0.0)` 处多了一个换行符：

**Fortran 输出：**
```
A(                    12 ) =  (0.000000000000000E+000,0.000000000000000E+000)
```

**C++ 输出：**
```
A(                    12 ) = 
 (0.000000000000000E+000,0.000000000000000E+000)
```

原因是 `write.h` 中列表导向输出的换行决策使用了过度保守的 `est = 54` 作为 `f2c_dcomplex` 的预估列宽。当 `col_pos = 30`（`A(12) = ` 占 30 列）时，`30 + 54 = 84 > 80`（ifort 默认行宽）导致误触发换行。实际 `f2c_dcomplex` 输出如 ` (0.000...,0.000...)` 最大宽度为 47 字符，`30 + 47 = 77 < 80` 不应换行。

## 修改方案

### 阶段 1：COMPLEX 与 INTEGER 比较

在 `deepf2c/runtime/common.h` 中为 `f2c_complex` 和 `f2c_dcomplex` 添加与标量类型的 `operator==` 和 `operator!=` 重载：

| 左侧类型 | 右侧类型 | 语义 |
|---------|---------|------|
| `f2c_complex` | `f2c_real` | 比较实部，虚部视为 0 |
| `f2c_dcomplex` | `f2c_double` | 同上（双精度版本） |
| `f2c_complex` | `int` | 整数提升为 `f2c_real`，虚部视为 0 |
| `f2c_dcomplex` | `int` | 整数提升为 `f2c_r8`，虚部视为 0 |

所有重载均遵循 Fortran 语义：复数与标量比较时，将标量视为虚部为零的复数。

### 阶段 2：修正复数列表导向输出列宽估计

将 `write.h` 中 `f2c_complex` 和 `f2c_dcomplex` 的预估列宽（`est`）和列位置增量（`col_pos`）从保守的 54 调整为更准确的值：

| 类型 | 旧值 | 新值 | 计算依据 |
|------|------|------|----------|
| `f2c_complex` | 54 | 36 | 单精度正负号最大约 16 字符/分量 + 开销 = `  (16,16)` ≈ 35，取 36 |
| `f2c_dcomplex` | 54 | 48 | 双精度正负号最大约 22 字符/分量 + 开销 = `  (22,22)` ≈ 47，取 48 |

`fortran_list_real<15>` 在 E 格式下最大输出宽度为 24 字符（FieldWidth=24），strip 后最大 22 字符（如 `-1.23456789012345E+123`）；`fortran_list_real<9>` 最大输出宽度为 17 字符，strip 后最大 16 字符。

## 文件变更

1. `deepf2c/runtime/common.h` — 新增 8 个复数与标量类型的 `operator==`/`operator!=` 重载
2. `deepf2c/runtime/write.h` — 将 `f2c_complex` 和 `f2c_dcomplex` 的 `est` 和 `col_pos` 增量从 54 调整为 36/48

## 影响

- `complex_compare_integer`: convert PASS → build PASS → diff PASS ✅
- 其他复数相关测试不受影响（16 个 complex 测试全部 PASS 无回归）
- 更准确的列宽估计避免了在边角情况下不必要的换行
