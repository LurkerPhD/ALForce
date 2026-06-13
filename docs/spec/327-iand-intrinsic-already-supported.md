# fix: IAND intrinsic — already supported by existing pipeline

## 问题描述

`test/intrinsic_func_iand.f` 测试用例在 Fortran→C++ 转换过程中使用了 `IAND` 内建函数（按位与运算）。

```fortran
program prog1
    implicit none
    integer c, a, b
    a = 85
    b = 170
    c = iand(a, b)
    print *, 'the value of iand ', a, ' and ', b, ' is ', c
end program
```

预期输出：
```
 the value of iand                    85  and                   170  is                      0
```

## 根因分析

`IAND` 内建函数已在 `ast_nodes.py` 的 `FORTRAN_INTRINSIC_TO_C` 映射表中定义为 `f2c::bit_iand`。
`bit_iand` 实现已存在于 `runtime/common.h` 中，使用 C++ 的 `&` 运算符进行按位与运算。

因此 `intrinsic_func_iand` 案例无需额外代码修改即可通过。

## 变更文件

无需变更已有代码。

## 测试结果

```
[1/1] PASS intrinsic_func_iand
```

Detailed log:
```
Phase                Total    PASS    DIFF    FAIL    SKIP     Time
────────────────── ─────── ─────── ─────── ─────── ─────── ────────
1 Configure              1       1       0       0       0     2.8s
3 Convert                1       1       0       0       0     0.3s
4 C++ Build              1       1       0       0       0     1.0s
5 Compare                1       1       0       0       0     0.0s
────────────────── ─────── ─────── ─────── ─────── ─────── ────────
Overall                  1       1       0       0       0     4.3s
```

## 状态

✅ 已完成
