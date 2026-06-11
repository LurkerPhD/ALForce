# DOT_PRODUCT 内置函数原始数组重载

## 问题描述

`test/dot_product.f` 使用 Fortran `DOT_PRODUCT(a, b)` 计算两个三维向量的点积。生成的 C++ 代码调用 `f2c::dot_product(a, b)` 时，参数 `a` 和 `b` 是原始 C 数组 `f2c_real[3]`，但运行时的 `dot_product` 模板函数只接受 `const arr1d<T>&` 类型：

```
error: no matching function for call to 'dot_product(f2c_real [3], f2c_real [3])'
note: candidate: 'T f2c::dot_product(const arr1d<T>&, const arr1d<T>&)'
note:   mismatched types 'const f2c::arr1d<T>' and 'f2c_real [3]' {aka 'double [3]'}
```

### 原因

代码生成器将 `DOT_PRODUCT(a, b)` 映射为 `f2c::dot_product(a, b)`（见 `ast_nodes.py` 中的 `FORTRAN_INTRINSIC_TO_C` 映射表）。对于局部静态数组变量（如 `f2c_real a[3]`），生成器以原始 C 数组形式传递，而运行时的 `dot_product` 仅提供 `arr1d<T>` 版本的重载。

## 修复方案

### 修改: `deepf2c/runtime/array_intrinsics.h`

在已有的 `dot_product(const arr1d<T>&, const arr1d<T>&)` 之后添加原始 C 数组重载：

```cpp
template<typename T, std::size_t N1, std::size_t N2>
inline T dot_product(const T (&a)[N1], const T (&b)[N2]) {
    T s = T(0);
    std::size_t n = N1 < N2 ? N1 : N2;
    for (std::size_t i = 0; i < n; i++) {
        s += a[i] * b[i];
    }
    return s;
}
```

该模式与运行时的 `abs(const T (&arr)[N])` 原始数组重载一致（参见 `array_intrinsics.h` 第 21 行）。

## 影响范围

- **新增 PASS**: `dot_product`
- **无回归风险**: 重载仅匹配原始 C 数组参数，现有 `arr1d<T>` 调用不受影响

## 生成代码

```fortran
! Fortran 源码
result = DOT_PRODUCT(a, b)
```

```cpp
// 生成的 C++
result = f2c::dot_product(a, b);
// a 和 b 为 f2c_real[3] → 匹配原始数组重载
```
