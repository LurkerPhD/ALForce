# PARAMETER 用于哑参和 COMMON 数组维度

## 问题描述

`test/parameter_for_arg_and_cmn_dim.f` 中 PARAMETER 常量 `isz=2` 同时用于：
- 哑参数 `nums_arg` 的维度声明：`dimension nums_arg(isz)`
- COMMON 块数组 `nums_cmn` 的维度声明：`dimension nums_cmn(isz)`

```fortran
subroutine sub(nums_arg)
parameter(isz=2)
dimension nums_arg(isz)
dimension nums_cmn(isz)
common /scr/ nums_cmn
```

## 修复方案

**无需修改代码** — 该案例已通过以下已有机制自然解决：

1. **代码生成器** 正确将 `parameter(isz=2)` 转换为 `constexpr f2c_integer isz = 2;`
2. `constexpr` 保证 `isz` 是编译期常量，可合法用于 C++ 数组维度
3. COMMON 块数组通过 `common_arr<>` 模板正确处理
4. WRITE 语句中的隐式 DO 循环通过 `f2c::ido(1, isz, ...)` 正确使用 PARAMETER 值

## 影响范围

- **新增 PASS**: `parameter_for_arg_and_cmn_dim`
- **无回归风险**: 仅依赖已有的 PARAMETER 和 COMMON 代码生成路径
