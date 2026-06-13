# fix: PARAMETER complex literal type mismatch with --real8

## 问题描述

`test/parameters_2.f` 包含 COMPLEX PARAMETER 变量，其值为 `(re, im)` 形式的复数字面量：

```fortran
program prog
complex zero, one_two, three_four
parameter(zero=(0.0e+0,0.0e+0))
parameter(three=3)
parameter(four=three+1)
parameter(one_two=(1.0e+0,2.0e+0), three_four=(three,four))
write(6, *) zero
write(6, *) one_two
write(6, *) three_four
end
```

使用 `--real8` 时，默认 `COMPLEX` 提升为 `COMPLEX*16`（即 `f2c_dcomplex`），但生成的 C++ 代码中复数字面量使用 `f2c_complex{...}`（单精度 float 分量），无法赋值给 `constexpr f2c_dcomplex` 变量：

```
error: conversion from 'f2c_complex' to non-scalar type 'const f2c_dcomplex' requested
```

## 修改方案

在 `deepf2c/codegen/generator.py` 的 PARAMETER 处理分支（`var_type == "PARAMETER"`）中，当生成复数字面量后，检查目标变量类型是否为 `f2c_dcomplex`。如果是，将 `f2c_complex{` 替换为 `f2c_dcomplex{`。

已有类似逻辑存在于 `_emit_assignment()` 方法中（第 7467-7472 行），但 PARAMETER 声明走的是另一条代码路径（第 9673-9720 行），未使用该修正。

## 变更文件

| 文件 | 变更说明 |
|------|---------|
| `deepf2c/codegen/generator.py` | 在 PARAMETER 声明分支添加与 `_emit_assignment()` 相同的 COMPLEX 字面量类型修正 |

## 测试结果

```
Phase 4: Run & compare (1 tests)
    [1/1] PASS parameters_2

  ─────────────────────────────────────────────────────────────────────
                          Test Results Summary                       
  ─────────────────────────────────────────────────────────────────────
  Phase                 TOTAL       SKIP       FAIL       PASS       Time
  ──────────────── ────────── ────────── ────────── ────────── ──────────
  2 转换                      1          0          0          1       0.4s
  3 C++构建                   1          0          0          1       0.9s
  4 运行对比                    1          0          0          1       0.0s
  ──────────────── ────────── ────────── ────────── ────────── ──────────
  Overall                   1          0          0          1       3.6s
  ```

已有 COMPLEX/PARAMETER 相关测试不受影响：complex, complex2, complex3, dynamic_parameters_2, compexREAL, compexOP 均 PASS。
