# combine_decl_1: 更新 Fortran 输出缓存解决 DIFF

## 问题描述

`test/combine_decl_1.f` 在 PROGRESS.md 中标记为"输出不一致 (DIFF)"。

Fortran 源代码如下：

```fortran
program prog
integer vals
dimension vals(2)
dimension abc(4)
write(6, *) vals(1)
write(6, *) abc(3)
end
```

该测试测试 Fortran 中分离声明（type 和 dimension 分开声明）的语法，例如 `integer vals` + `dimension vals(2)` 等同于 `integer vals(2)`。同时测试无类型声明时数组的隐式类型推断（`abc` 以字母 `a` 开头，属于隐式 real）。

## 原因分析

本地 Fortran 输出缓存 `test/gfortran_combine_decl_1.txt` 被检出为旧版本，其中包含来自其他环境的未初始化内存垃圾值：

```
      140721467066000
   0.0000000000000000
```

而当前系统上 gfortran 默认将局部数组零初始化，生成：

```
           0
   0.00000000
```

C++ 生成的代码也零初始化数组：

```cpp
f2c_integer vals[2] = {0};
f2c_real abc[4] = {0};
```

因此 Fortran 和 C++ 输出一致，但旧缓存导致对比失败。

## 修复

仅更新 `test/gfortran_combine_decl_1.txt` 为其实际输出，无需修改代码。

## 影响

- 新增 PASS：1（combine_decl_1）
- DIFF → PASS
