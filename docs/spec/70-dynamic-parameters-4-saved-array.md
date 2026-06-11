# SAVE 数组与 PARAMETER 表达式维度

## 问题描述

`test/dynamic_parameters_4.f` 中定义了一个 `SAVE` 数组 `nums`，其维度为 `base_size*2`，其中 `base_size` 是 `PARAMETER` 常量。案例要求：

1. 数组 `nums` 维度由 PARAMETER 表达式的乘积决定
2. 数组带有 `SAVE` 属性（保留上一次调用时的值）
3. 两次调用 `sub(2)` 和 `sub(3)` 时，`nums` 的值在原有基础上累加

```fortran
integer base_size
parameter(base_size=3)
dimension nums(base_size*2)
save nums
```

## 修复方案

**无需修改代码** — 该案例已通过此前对 SAVE 数组 (#36 `save_0`) 和 PARAMETER 表达式维度的基础支持而自然解决。

生成的 C++ 代码：

```cpp
constexpr f2c_integer base_size = 3;      // PARAMETER → constexpr
static f2c_integer nums[base_size*2] = {0}; // SAVE + 表达式维度
```

关键点：
- `constexpr` 保证了 `base_size*2` 是编译期常量，满足 C++ 静态数组要求
- `static` 修饰符实现 Fortran `SAVE` 语义
- 数组初始化 `= {0}` 确保首次调用时归零

## 影响范围

- **新增 PASS**: `dynamic_parameters_4`
- **无回归风险**: 仅依赖已有的 SAVE 数组代码生成路径
