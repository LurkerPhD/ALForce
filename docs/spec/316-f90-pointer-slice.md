# fix: f90_pointer_slice — F90 POINTER array section slice `p => a(2:5)` 已支持

## 问题描述

测试 `f90_pointer_slice.f` 验证 F90 POINTER 数组切片指向功能：

```fortran
program pointer_slice
implicit none
real, pointer :: p(:)
real, target  :: a(6)
a = (/1, 2, 3, 4, 5, 6/)
p => a(2:5)   ! 指向数组的一个切片

print *, "p points to a(2:5):"
print *, p

p(1) = 99.0
print *, "After modifying p(1), a = ", a
end program pointer_slice
```

预期输出（ifort -i8 -r8）：
```
 p points to a(2:5):
   2.00000000000000        3.00000000000000        4.00000000000000     
   5.00000000000000     
 After modifying p(1), a =    1.00000000000000        99.0000000000000     
   3.00000000000000        4.00000000000000        5.00000000000000     
   6.00000000000000     
```

## 修改方案

无需代码修改。该案例由已有功能自动支持：

1. **前次修复 (`269-pointer-target-array-section.md`)** — 已处理 `parr => arr(lo:hi)` 形式的数组切片指针赋值，在 `_emit_pointer_assignment` 中处理 `ArrayRef` 节点生成 `p.assign(&arr[offset], &arr[offset] + count)`
2. **前次修复 (`270-pointer-associate-bound.md`)** — 已处理 `arr(lo:)` 无上界情况

本次案例 `p => a(2:5)` 是 `lo:hi` 完整边界指定，落入已有代码路径（generator.py 第 7448-7479 行），自动生成正确代码：

```cpp
p.assign(&a[1], &a[1] + 4);  // a(2:5) = 4 elements, 0-based offset 1
```

## 变更文件

无。

## 测试结果

```text
$ python3 run.py --int8 --real8 --clean f90_pointer_slice --run diff --fc ifort
...
Phase 5 Compare: 1/1 PASS  f90_pointer_slice
```
