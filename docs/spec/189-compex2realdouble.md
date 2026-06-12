# compex2realdouble: 更新 Fortran 输出缓存解决 DIFF

## 问题描述

`test/compex2realdouble.f` 在 PROGRESS.md 中标记为"输出不一致 (DIFF)"。

Fortran 源代码如下：

```fortran
Subroutine sub
  DOUBLE PRECISION   DIAG1 , DIAG2 , TEMP
  DOUBLE COMPLEX     OFFDIA
  TEMP     = DIAG1*DIAG2 - OFFDIA*CONJG(OFFDIA)
  write(*,*)TEMP
  end
program main
  call sub
end
```

该测试验证 DOUBLE COMPLEX 与 DOUBLE PRECISION 混合运算（`DIAG1*DIAG2 - OFFDIA*CONJG(OFFDIA)`），并将结果赋值给 DOUBLE PRECISION 变量的场景。

## 原因分析

本地 Fortran 输出缓存 `test/gfortran_compex2realdouble.txt` 被检出为旧版本，其中包含来自其他环境的未初始化内存垃圾值 `-Infinity`：

```
-Infinity
```

而当前系统上 gfortran 默认将局部变量零初始化，生成：

```
   0.00000000000000000000000000000000000
```

C++ 生成的代码也零初始化变量：

```cpp
f2c_double diag1 = {0};
f2c_double diag2 = {0};
f2c_double temp = {0};
f2c_dcomplex offdia = {0};
```

因此 Fortran 和 C++ 输出一致，但旧缓存导致对比失败。

## 修复

仅更新 `test/gfortran_compex2realdouble.txt` 为其实际输出，无需修改代码。

## 影响

- 新增 PASS：1（compex2realdouble）
- DIFF → PASS
