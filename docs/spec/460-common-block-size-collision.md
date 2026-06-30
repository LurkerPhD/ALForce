# COMMON 块尺寸计算变量名冲突修复

## 问题描述

当 DeepF2C 处理包含 COMMON 块的 Fortran 文件时，`_build_common_block_info()`
中的 `dim_map` 和 `type_map` 基于**所有编译单元的全局声明**构建。

如果一个变量名在同一文件的不同函数中既出现在 COMMON 块中（作为标量），
又出现在 DIMENSION 或类型声明中（作为数组），
则该全局映射会错误地将数组维度应用到 COMMON 块变量的尺寸计算中，
导致 COMMON 块尺寸被大幅膨胀。

### 具体影响：NASTRAN-95 的 mis/cyct2b 转化

在 NASTRAN-95 的全量编译中，`COMMON /UNPAKX/` 在多处被使用。
变量 `IOUT` 在 `oscxrf.f` 中被声明为 `INTEGER IOUT(32)`，
但在其他很多文件（如 `fa1pki.f`）中作为 COMMON `/UNPAKX/` 的标量使用。
全局 `dim_map` 收集到 `IOUT(32)` 后，导致 `/UNPAKX/` 的尺寸被错误计算为 20 字节
（本应为 16 字节）。

## 修复方案

在 `_build_common_block_info()` 中，为每个编译单元独立构建其局部的 
`unit_dim_map` 和 `unit_type_map`，而不是使用跨所有单元的全局映射。

具体改动：

- 移除全局的 `dim_map` 和 `type_map` 变量
- 在 COMMON 块尺寸计算循环中，为每个 `unit` 构建局部的 `unit_dim_map` 和 `unit_type_map`
- PARAMETER 值（程序级常量）和 IMPLICIT 规则仍保持全局范围

## 测试用例

新增 `tests/comsize_collision.f`：

```
program main
  common /testblk/ a, b, c, d
  integer a, b, c, d
  ...
end

subroutine setter
  dimension a(10)   ! 不应影响 COMMON /TESTBLK/ 中 a 的尺寸
  ...
end
```

修复前：`/testblk/` 被错误计算为 104 字节（int8 模式）
修复后：`/testblk/` 正确计算为 32 字节（int8 模式）/ 16 字节（i4 模式）

## 修改文件

- `src/codegen/generator.py` — `_build_common_block_info()` 方法
- `tests/comsize_collision.f` — 新增测试用例
