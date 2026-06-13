# fix: f90_pointer_allocate — F90 pointer ALLOCATE/DEALLOCATE with ptr_array

## 问题描述

`test/f90_pointer_allocate.f` 包含 F90 指针的 ALLOCATE/DEALLOCATE 操作及 ASSOCIATED 检查：

```fortran
program pointer_deallocate
implicit none
real, pointer :: p(:)
integer :: i

allocate(p(5))
p = (/1,2,3,4,5/)

print *, "Before deallocate:"
print *, " associated(p) =", associated(p)
print *, " p =", p

deallocate(p)

print *, "After deallocate:"
print *, " associated(p) =", associated(p)
if (.not. associated(p)) then
    print *, "p is now disassociated (invalid)"
end if
end program pointer_deallocate
```

该案例在已有代码基础上直接 PASS，无需额外修改。

## 修改方案

已有 runtime 支持：
- `deepf2c/runtime/f2c_ptr_array.h` 中 `ptr_array` 类提供了 `resize()`（对应 ALLOCATE）、`clear()` + `shrink_to_fit()`（对应 DEALLOCATE）
- `f2c::associated()` 函数检查指针关联状态
- 代码生成器自动将 `ASSOCIATED(p)` 映射为 `f2c::associated(p)`
- 数组构造器 `(/1,2,3,4,5/)` 通过 `f2c_real const _f2c_tmp[]` 临时数组 + `std::copy` 实现

## 变更文件

| 文件 | 变更说明 |
|------|---------|
| 无 | 已有 runtime 和 codegen 直接支持，无需修改 |

## 测试结果

```
$ python3 run.py --int8 --real8 --clean f90_pointer_allocate
...
Phase 5: Compare ... PASS f90_pointer_allocate
```
