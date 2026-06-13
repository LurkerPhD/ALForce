# fix: allocatable-array-constructor-reallocation — Allocatable array reallocation on array constructor assignment

## 问题描述

Fortran allocatable 数组在赋值时，若等号右侧为数组构造器（如 `(/1,2,3,4,5/)`），Fortran 2003+ 标准要求自动重分配（reallocation）以匹配右侧大小。

**Fortran 源码** (`test/allocatable.f`):
```fortran
subroutine foo
    implicit none
    integer, allocatable :: jtab(:)
    allocate(jtab(11))
    jtab = (/1,2,3,4,5/)
    print*, jtab
end subroutine

program main
    call foo
end program
```

**错误现象**:
- ifort 输出: 仅 5 个值 `1 2 3 4 5`
- C++ 输出: 11 个值（前 5 个为 1-5，后 6 个为 0）

## 修改方案

在 `deepf2c/codegen/generator.py` 的 `_emit_assignment` 方法中，当 ArrayConstructor 赋值目标为 allocatable 数组（`std::vector`）时，改用 C++ 的 `initializer_list` 赋值操作符，触发 `std::vector::operator=(std::initializer_list)` 自动重分配，而非 `std::copy`。

**关键修改**:
在 ArrayConstructor 赋值分支（`else` 已声明分支）开头，检测目标是否为 deferred-shape 非指针数组：
- 读取 `_get_var_dim(tgt_key)` 获取维度信息
- 检查维度是否包含 `[":"]`（deferred-shape）
- 排除 `_pointer_vars` 中的指针数组（`f2c::ptr_array`）
- 如果符合条件，直接生成 `tgt = {items};` 并返回

## 变更文件

| 文件 | 变更内容 |
|------|----------|
| `deepf2c/codegen/generator.py` | 在 `_emit_assignment` 的 ArrayConstructor → 已声明变量分支开头添加 deferred-shape 检测和 initializer_list 赋值 |

## 测试结果

```bash
$ python3 run.py --clean --int8 --real8 --fc ifort allocatable
Phase 1: Convert ... ✓
Phase 2: CMake configure ... ✓
Phase 3: C++ Build ... ✓
Phase 4: Compare ... PASS allocatable

$ python3 run.py --clean --int8 --real8 --fc ifort allocatable allocatable_f90 f90_pointer_allocate f90_pointer_deallocate
4 built, 0 failed
allocatable: PASS
allocatable_f90: PASS
f90_pointer_allocate: PASS
f90_pointer_deallocate: PASS
```

PASS 确认。指针数组（`f90_pointer_allocate` / `f90_pointer_deallocate`）也保持 PASS，未受变更影响。
