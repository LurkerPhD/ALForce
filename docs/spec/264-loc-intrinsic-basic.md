# fix: loc — LOC intrinsic for array elements

## 问题描述

`test/loc.f` 之前处于 `convert失败` 状态。该测试用例使用 Fortran `LOC()` 内置函数计算数组元素地址差：

```fortran
PROGRAM test_loc
IMPLICIT NONE
INTEGER int_array(5)
REAL real_array(3, 3)
! ...
PRINT *, 'LOC of integer array (first element): ', 
 *LOC(int_array(5)) - LOC(int_array(1))
PRINT *, 'LOC of real array (first element): ', 
 *LOC(real_array(3, 3)) - LOC(real_array(1, 1))
END PROGRAM test_loc
```

`LOC()` 返回变量的内存地址（整数），用于计算两个数组元素之间的字节偏移量。

## 修改方案

无需实际修改。`LOC()` 内置函数在 spec 58 (cray_pointer_basic) 中已实现：

1. **`deepf2c/runtime/intrinsics.h`** — 添加了 `loc(T& x)` 和 `loc(T* x)` 重载模板，返回变量地址转换为 `f2c_integer`
2. **`deepf2c/codegen/generator.py`** — `_intrinsic_call_map` 中已将 `loc` 映射到 `f2c::loc`

生成的 C++ 代码使用 `f2c::loc()` 包装，对数组元素使用 `f2c::loc(int_array[(5 - 1)])` 等调用。

## 变更文件

仅更新：
- `PROGRESS.md` — `loc` 从 `❌ convert失败` 移至 `✅ 已完成 (PASS)`

## 测试结果

```
$ python3 run.py --fc ifort --int8 --real8 --clean --compare-mode live loc
...
Phase 5: Run & compare (1 tests)
    [1/1] PASS loc
```

验证通过：ifort 编译运行的 Fortran 输出与生成的 C++ 输出完全一致。
