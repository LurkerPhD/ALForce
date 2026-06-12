# MATMUL Real/Double 类型支持

## 问题描述

`test/matmul_real.f` 使用 Fortran 内建函数 `matmul` 对 `real`（单精度）和 `real*8`（双精度）矩阵进行乘法运算。此前该案例因 C++ 编译失败被标记为 build 失败。

## 分析过程

`matmul_real` 与 `matmul`（已由 #110 修复）的核心区别在于使用了 `real` 和 `real*8`（`f2c_real` 和 `f2c_r8`）类型。经检查：

1. `runtime/` 中 `f2c::matmul` 已实现为模板函数，支持 `f2c_real` 和 `f2c_r8` 类型
2. 生成器正确识别了 `matmul(A, B)` 和 `matmul(AD, BD)` 调用，生成了对应的 `f2c::arr2d<f2c_real>` 和 `f2c::arr2d<f2c_r8>` 包装
3. 生成的 C++ 代码正确使用 `std::copy` 将临时结果复制回目标数组

## 修改内容

无需修改代码。`matmul` 的模板实现和代码生成已在之前的开发中完成，支持所有数值类型。

## 影响

- **新增 PASS**: matmul_real
- 相关案例 `matmul_complex` 仍需后续处理（已由 #112 处理完成）
