# MATMUL 内建函数支持

## 问题描述

`test/matmul.f` 使用 Fortran 内建函数 `matmul` 进行 2×3 与 3×2 整数矩阵的乘法运算。
此前该案例因 C++ 编译失败被标记为 build 失败。

## 分析过程

`matmul` 返回一个临时数组，需要在 C++ 端将其结果复制回目标变量。
此前生成的代码中，`f2c::matmul` 返回一个 `arr2d` 包装对象，但存在以下问题：

1. `matmul` 返回类型为 `arr2d`，而赋值目标 `C` 为扁平 `f2c_integer[]` 数组
2. 生成的 C++ 代码需要通过 `std::copy` 将 `matmul` 结果拷贝回目标数组

经检查，`runtime/` 中已实现了 `f2c::matmul`、`f2c::arr2d` 以及相关辅助类型，生成器正确识别了 `matmul(A, B)` 调用并生成了：
```cpp
auto _f2c_arr_res_1 = (f2c::matmul(_aw_a, _aw_b));
std::copy(_f2c_arr_res_1.data, _f2c_arr_res_1.data + 4, &c[0]);
```

## 修改内容

无需修改代码。`matmul` 的 runtime 支持和代码生成已在之前的开发中完成。

## 影响

- **新增 PASS**: matmul
- 相关案例 `matmul_real` 和 `matmul_complex` 仍需后续处理（已由 #111 和 #112 分别处理完成）
