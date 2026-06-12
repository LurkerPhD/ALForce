# complex_compare_integer: COMPARE with INTEGER comparison in Fortran to C++

## 问题描述

测试用例 `test/complex_compare_integer.f` 在 C++ 编译阶段失败（原标记为 convert失败，实际 convert 成功但 build 失败）。Fortran 代码中将 COMPLEX 变量与整数字面量进行 `.EQ.` 比较：

```fortran
if(work(nrow+k1) .eq. -1234567) then
    A(IPOIN1-(N-K1)) = zero
```

在 Fortran 中，比较 COMPLEX 与 INTEGER 是合法的——将 INTEGER 视为实部为该整数、虚部为零的 COMPLEX 值。

## 修改方案

在 `deepf2c/runtime/common.h` 中为 `f2c_complex` 和 `f2c_dcomplex` 添加与标量类型的 `operator==` 和 `operator!=` 重载：

| 左侧类型 | 右侧类型 | 语义 |
|---------|---------|------|
| `f2c_complex` | `f2c_real` | 比较实部，虚部视为 0 |
| `f2c_dcomplex` | `f2c_double` | 同上（双精度版本） |
| `f2c_complex` | `int` | 整数提升为 `f2c_real`，虚部视为 0 |
| `f2c_dcomplex` | `int` | 整数提升为 `f2c_r8`，虚部视为 0 |

所有重载均遵循 Fortran 语义：复数与标量比较时，将标量视为虚部为零的复数。

## 文件变更

1. `deepf2c/runtime/common.h` — 在现有复数比较运算符后新增 8 个 `operator==`/`operator!=` 重载（复数与标量类型比较）

## 影响

- `complex_compare_integer`: convert PASS → build PASS → diff PASS ✅
- 对其他使用复数与标量值比较的测试案例（如 `complex_example`、`complex_to_scalar`）也可能有帮助
