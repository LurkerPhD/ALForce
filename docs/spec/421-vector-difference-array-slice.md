# fix: vector_difference — array slice assignment with arithmetic expression — 421

## 问题描述

`test/vector_difference.f` 包含数组切片赋值与算术表达式组合：
```fortran
a(1:3) = pont(1:3,2) - pont(1:3,1)
```

右侧为两个数组切片的逐元素相减，左侧为相同范围的切片赋值。该语句已在代码生成器中正确实现，无需额外修改。

**Fortran 源码（`test/vector_difference.f`）**：
```fortran
program vector_difference
implicit none
real*8 :: pont(3,4)
real*8 :: a(3)
integer :: i, j

! 使用循环初始化pont数组
pont(1,1) = 1.0d0
pont(2,1) = 2.0d0
pont(3,1) = 3.0d0
pont(1,2) = 4.0d0
pont(2,2) = 5.0d0
pont(3,2) = 6.0d0
pont(1,3) = 7.0d0
pont(2,3) = 8.0d0
pont(3,3) = 9.0d0
pont(1,4) = 10.0d0
pont(2,4) = 11.0d0
pont(3,4) = 12.0d0

! 计算向量差
a(1:3) = pont(1:3,2) - pont(1:3,1)

! 输出结果
print *, '点1坐标:', pont(1,1), pont(2,1), pont(3,1)
print *, '点2坐标:', pont(1,2), pont(2,2), pont(3,2)
print *, '向量差a = 点2 - 点1:', a(1), a(2), a(3)
end program vector_difference
```

## 修改方案

本案例无需修改代码。代码生成器已正确处理：
1. 数组切片赋值 `a(1:3) = ...` 生成展开的 for 循环
2. 两侧切片 `pont(1:3,2) - pont(1:3,1)` 在循环中逐元素计算
3. `real*8` 类型正确映射到 `f2c_r8`

## 变更文件

| 文件 | 变更说明 |
|------|---------|
| 无 | 无需修改；代码生成器已正确处理数组切片与算术表达式组合 |

## 测试结果

```text
$ python3 run.py --fc ifort --clean vector_difference
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS vector_difference

$ python3 run.py --fc ifort --int8 --real8 --clean vector_difference
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS vector_difference
```

回归通过：`add_reals`、`array_ops` 等已 PASS 案例不受影响。
