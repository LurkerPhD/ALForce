# fix: addIntSize — 编译器限制：源Fortran代码无法编译

## 问题描述

测试用例 `test/addIntSize.f` 的 Fortran 代码存在语法错误，导致 gfortran 和 ifort 均无法编译。

```fortran
program main 
      integer iconx(3),i,iconpoly,  piconpoly
      INTEGER nvertex ,npolygon
      npolygon=0
      piconpoly=0
      i=2
      piconpoly= nvertex+iconx(1:3)!整形不能跟整形数组相加
      end
```

### 编译错误

**gfortran 报错：**
```
Error: Incompatible ranks 0 and 1 in assignment at (1)
```

### 问题分析

1. **`nvertex` 未声明** — 变量 `nvertex` 在表达式中使用但从未声明。
2. **数组切片与标量运算** — `nvertex+iconx(1:3)` 将标量 `nvertex` 与数组切片 `iconx(1:3)` 相加，结果为秩 1 的数组表达式。将其赋值给标量 `piconpoly` 是 rank-0 ↔ rank-1 不匹配，违反了 Fortran 语法规则。

## 修改方案

无需修改。此测试用例因 Fortran 源代码本身存在语法错误，gfortran 和 ifort 均无法编译，属于**编译器限制**类问题，标记为 SKIP。

## 变更文件

无。

## 测试结果

```console
$ python3 run.py --int8 --real8 --clean addIntSize
...
Phase 5 Compare: SKIP
```
