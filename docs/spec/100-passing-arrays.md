# passing_arrays: 数组参数被错误识别为外部函数参数

## 问题描述

测试用例 `test/passing_arrays.f` 在 C++ 编译阶段失败。Fortran 代码如下：

```fortran
subroutine sub(num, nums1, nums2)
dimension nums1(6)
dimension nums2(2,3)
write(6, '(i1)') num
do i=1,6
    write(6, '(i2)') nums1(i)
enddo
do i=1,2
    do j=1,3
        write(6, '(i2)') nums2(i,j)
    enddo
enddo
end

program prog
dimension nums(6)
nums(1) = 3
do i=2,6
    nums(i) = nums(i-1) + i
enddo
call sub(nums, nums, nums)
end
```

生成的 C++ 代码缺少 `nums1` 和 `nums2` 的 `void*` → typed pointer 转型语句，导致编译错误：
```
error: 'nums1' was not declared in this scope; did you mean 'num'?
error: 'nums2' was not declared in this scope; did you mean 'num'?
```

## 问题定位

在 `_emit_subroutine()` 的 `external_param_names` 检测逻辑中，Fortran 数组访问 `nums1(i)` 的语法与函数调用相同，解析器生成了 `FunctionCall` 节点。`_collect_func_call_names()` 将这些名字错误地收集为"函数调用"，导致 `pname_low in func_call_names_in_body` 为 True。

由于外部函数参数不生成 `void*` 转型代码，`nums1` 和 `nums2` 的指针转型被跳过，最终生成的 C++ 代码中这些变量未被声明。

## 修复方案

在 `_emit_subroutine()` 中，外部函数参数检测的第一个条件增加 `and pname_low not in param_dims` 检查：

```python
# Before (line 2686):
if pname_low in func_call_names_in_body:
    external_param_names.add(pname_low)

# After:
if pname_low in func_call_names_in_body and pname_low not in param_dims:
    # Only treat as external function if it has no dimension declaration
    # (Fortran array access has same syntax as function call, so we must
    # exclude parameters that are declared as arrays)
    external_param_names.add(pname_low)
```

如果一个参数在例行程序体中有 DIMENSION 声明，它一定是数组参数而非外部函数，因此不应被加入 `external_param_names`。这确保了数组参数能获得正确的 `type* name = static_cast<type*>(_p_name)` 转型。

## 影响范围

- 修改文件: `deepf2c/codegen/generator.py`
- 影响: 修正了所有同时满足"在 I/O 列表中以 `name(args)` 形式使用"且"有 dimension 声明"的数组参数（如 `write(*,*) nums1(i)` 搭配 `dimension nums1(6)`）
- 不涉及: 不改变纯外部函数参数的处理（无 dimension 声明的函数参数），回归测试通过

## 状态

- ✅ PASS: `passing_arrays`
