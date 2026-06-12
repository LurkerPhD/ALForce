# SUM 数组内建函数 (sum)

## 概述

`test/sum.f` 测试 Fortran 内建 `SUM` 函数对一维数组的求和操作。该案例使用 `REAL A(5)` 数组并通过 `DATA` 初始化，然后调用 `SUM(A)` 计算数组元素总和。

## 问题

1. **`SUM` 未注册到内建函数映射表**：`FORTRAN_INTRINSIC_TO_C`（`ast_nodes.py`）中缺少 `SUM` 条目，导致代码生成器将其视为用户自定义函数，生成了 `sum_(&a[0])` 这种外部函数调用形式。
2. **缺少裸 C 数组的 `sum()` 重载**：运行时库 `array_intrinsics.h` 中已有 `f2c::sum(const arr1d<T>&)` 模板，但生成的 C++ 中使用的是 `f2c::data_var<f2c_real> a[5]` 裸数组，缺少对应的重载。

## 修复方法

### 1. `deepf2c/ast_nodes.py` — 注册 SUM 内建函数

在 `FORTRAN_INTRINSIC_TO_C` 字典中添加：
```python
"SUM": "f2c::sum",
```

这样代码生成器在遇到 `SUM(A)` 时生成 `f2c::sum(a)` 而非 `sum_(&a[0])`。

### 2. `deepf2c/runtime/array_intrinsics.h` — 添加裸 C 数组重载

在已有的 `sum(const arr1d<T>&)` 模板前添加裸数组重载：
```cpp
template<typename T, std::size_t N>
inline T sum(const T (&arr)[N]) {
    T s = T(0);
    for (std::size_t i = 0; i < N; i++) {
        s += arr[i];
    }
    return s;
}
```

此模板支持 `f2c::data_var<f2c_real> a[5]` 等裸 C 数组的直接求和。

## 状态

- Fortran 编译: ✅ PASS
- C++ 转换: ✅ PASS
- C++ 编译: ✅ PASS
- 输出对比: ✅ PASS

## 文件变更

| 文件 | 变更 |
|------|------|
| `deepf2c/ast_nodes.py` | 添加 `"SUM": "f2c::sum"` 到内建函数映射表 |
| `deepf2c/runtime/array_intrinsics.h` | 添加裸 C 数组的 `sum()` 模板重载 |
| `PROGRESS.md` | `sum` 从 build 移至 PASS，统计表更新 |
