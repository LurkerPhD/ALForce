# test/power_2.f PASS — 添加实数类型 pow 重载

## 问题描述

`test/power_2.f` 在转换后 C++ 编译失败：

```fortran
program prog
dimension vals(4)
vals(1) = 1.2
vals(2) = vals(1)**2
vals(3) = 2**vals(2)
vals(4) = vals(2)**vals(3)
write(6, '(4f5.2)') (vals(i), i=1,4)
end
```

生成的 C++ 代码调用 `f2c::pow()` 时，由于缺少实数类型（`f2c_real`）的重载，导致编译错误：

```
error: call of overloaded 'pow(f2c_real&, f2c_real&)' is ambiguous
```

## 根因分析

`runtime/intrinsics.h` 中已有的 `pow` 重载仅覆盖了：
- `pow(f2c_integer, f2c_integer)` — 整数 × 整数
- `pow(int, f2c_integer)` — int × 整数（仅 `F2C_INTEGER_IS_I8`）
- `pow(f2c_complex, f2c_real)` — 复数 × 实数指数
- `pow(f2c_dcomplex, f2c_double)` — 双精度复数 × 双精度指数

缺少以下实数类型组合：
- `pow(f2c_real, f2c_real)` — 实数 × 实数指数（`vals(2)**vals(3)`）
- `pow(f2c_real, f2c_integer)` — 实数 × 整数指数（兜底，`pow_int` 模板能处理但无直接 `pow` 重载）
- `pow(int, f2c_real)` — int 字面量 × 实数指数（`2**vals(2)`）

## 修改方案

### `deepf2c/runtime/intrinsics.h`

在 `pow` 重载区域的复数版本之前，新增三个实数类型重载：

```cpp
inline f2c_real pow(f2c_real x, f2c_real y) {
    return static_cast<f2c_real>(std::pow(x, y));
}

inline f2c_real pow(f2c_real x, f2c_integer m) {
    return pow_int(x, m);
}

inline f2c_real pow(int x, f2c_real y) {
    return static_cast<f2c_real>(std::pow(static_cast<f2c_real>(x), y));
}
```

- `pow(f2c_real, f2c_real)` — 委托给 `std::pow`，用 `static_cast<f2c_real>` 保证返回类型一致
- `pow(f2c_real, f2c_integer)` — 委托给 `pow_int` 模板，使用快速幂算法
- `pow(int, f2c_real)` — int 提升为 f2c_real，再使用 `std::pow`

## 影响范围

- **新增**: `power_2` 从 C++ 编译失败转为 PASS
- **无回归**: 已有实数 ** 整数的用例（如 `add_reals` 中使用 `pow_int`）不受影响
- **覆盖增强**: 实数 ** 实数的降级路径（如 `vals(2)**vals(3)`）和整数底 × 实数指数的路径（如 `2**vals(2)`）均得到正确处理
