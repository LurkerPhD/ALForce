# fix: sizeRev — Cray pointer variable type override

## 问题描述

`test/sizeRev.f` 的 C++ 编译失败：

```
error: invalid cast from type 'f2c_r8' {aka 'double'} to type 'f2c_real*' {aka 'double*'}
```

Fortran 源码：

```fortran
program main
integer icut,md,max_cuts
real*8 uvect0 sfdamvect1,psfdamvect1
dimension uvect0(3)
parameter(max_cuts=10)
pointer (psfdamvect1,sfdamvect1(3,max_cuts,*))
uvect0(1:3)=sfdamvect1(1:3,icut,md)
end
```

`psfdamvect1` 被声明为 `real*8`，但同时也是 Cray pointer 变量（用于存储地址）。代码生成器将其类型推断为 `f2c_r8`（double），后续 `reinterpret_cast<f2c_real*>(psfdamvect1)` 尝试将 double 值转为指针，C++ 不允许这种隐式转换。

## 修改方案

在 `deepf2c/codegen/generator.py` 的变量声明处理逻辑中，增加对 Cray pointer 变量的检测。当一个变量名是 Cray pointer（存在于 `_pointee_map` 的 values 中）时，强制将其类型设为 `f2c_ptr_int`（指针尺寸的整数类型），而非其原始 Fortran 声明类型。

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/codegen/generator.py` | 在 `_emit_variable_decl` 中 pointee skip 逻辑之后，增加 Cray pointer 变量类型覆盖：检测变量名是否在 `_pointee_map.values()` 中，若是则跳过常规类型推断，直接发射 `f2c_ptr_int` 声明 |

## 测试结果

```
Phase 4: Run & compare (1 tests)
    [1/1] PASS sizeRev
```
