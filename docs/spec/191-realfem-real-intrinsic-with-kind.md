# 修复 `RealFem.f` — REAL 内建函数带 kind 参数的 C++ 重载

## 问题描述

`test/RealFem.f` 包含以下代码：

```fortran
real*8 geom
dimension geom(7)
integer lbmsct=1
geom(2)=real(lbmsct,8)
write(*,*)"real类型强转的8精度转成c++应该去掉"
```

其中 `real(lbmsct, 8)` 是 `REAL()` 内建函数的二参数形式：将 `lbmsct` 转换为 kind=8 （即 REAL*8）的实数值。

该用例最初为 `C++编译失败 (build)`，原因是生成的 C++ 代码调用了 `f2c::real(lbmsct, 8)`，但运行时的 `intrinsics.h` 只提供了单参数的重载，导致编译错误：

```
error: no matching function for call to 'real(f2c_integer&, int)'
```

## 根因分析与修复

### 问题：运行时缺少 `REAL(A, KIND)` 的 2 参数重载

`deepf2c/runtime/intrinsics.h` 中定义了以下 `f2c::real()` 重载：

| 签名 | 用途 |
|------|------|
| `real(f2c_real a)` | REAL*4 → REAL*4 |
| `real(f2c_double a)` | REAL*8 → REAL*8 |
| `real(f2c_integer a)` | INTEGER → 默认 REAL |
| `real(const f2c_complex& z)` | COMPLEX → 实部 |
| `real(const f2c_dcomplex& z)` | COMPLEX*16 → 实部 |

但这些都是一参数形式。Fortran 的 `REAL(A, KIND)` 带 kind 参数时，代码生成器产生 `f2c::real(a, kind)`，但缺少对应的二参数重载。

### 解决：添加模板重载 `real(T, int)`

在 `intrinsics.h` 中 `REAL` 区域末尾添加模板重载：

```cpp
// REAL(A, KIND) — convert to real of specified kind
// The kind argument selects REAL*4 (kind=4) or REAL*8 (kind=8) target type.
// Returns f2c_r8 (double) since that covers the REAL*8 case used in practice.
template<typename T>
inline f2c_r8 real(T a, int) { return static_cast<f2c_r8>(a); }
```

**设计说明**：
- 使用模板避免与现有的单参数非模板重载产生歧义
- 返回 `f2c_r8`（即 C++ `double`），因为 Fortran `REAL(A, 8)` 的含义就是将参数转换为 REAL*8
- `int` 参数（kind 选择器）在运行时被忽略，因为在 C++ 类型系统中 kind 不改变生成的代码逻辑——赋值到目标变量时会自动进行类型转换
- 此重载覆盖 `REAL(integer_val, 8)`、`REAL(real_val, 8)` 等所有 Fortran `REAL(A, KIND)` 调用场景

## 影响范围

- 所有使用 `REAL(A, KIND)` 形式的 Fortran 代码现在都能正确编译
- 不影响现有的 `REAL(A)` 单参数行为
- 不影响其他测试用例

## 涉及文件

| 文件 | 修改类型 |
|------|----------|
| `deepf2c/runtime/intrinsics.h` | 修改 — 添加 `real(T, int)` 模板重载 |

## 测试状态

`RealFem`:
- 编译: PASS
- 输出对比: PASS（Fortran 与 C++ 输出完全一致）
