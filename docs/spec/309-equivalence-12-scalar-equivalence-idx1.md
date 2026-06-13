# fix: equivalence_12 — Scalar-array EQUIVALENCE starting at index 1

## 问题描述

`test/equivalence_12.f` 包含 6 个子程序，每个子程序将一个数组 `nums` 的元素用 EQUIVALENCE 绑定到标量变量上：

```fortran
subroutine sub1
dimension nums(1)
equivalence(nums(1), n1)
nums(1) = 12
write(6, *) n1
end
```

类似模式扩展到 sub2–sub6，每个子程序有更多等价变量（n1..n6）：
- sub2：`nums(2)` ↔ `n2`，数组起始下标为 1
- sub3：`nums(3)` ↔ `n3`，以此类推
- 每个子程序通过写数组等价后的标量变量来验证内存共享

所有 EQUIVALENCE 的数组起始下标均为 1（无偏移）。

## 修改方案

本案例无需修改代码，现有处理逻辑已正确生成 C++ 引用别名：

```cpp
// EQUIVALENCE aliases
f2c_integer& n1 = nums[(1 - 1)];
f2c_integer& n2 = nums[(2 - 1)];
```

通过 C++ 引用别名实现：`n1` 引用 `nums[0]`，`n2` 引用 `nums[1]`，完全等价于 Fortran 的 EQUIVALENCE 语义。

## 变更文件

无。案例直接 PASS。

## 测试结果

```
$ python3 run.py --fc ifort --int8 --real8 --clean equivalence_12
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS equivalence_12
...
```

回归测试（相关 EQUIVALENCE 案例均 PASS）：
```
equivalence        PASS
equivalence_01     PASS
equivalence_02     PASS
equivalence_03     PASS
equivalence_08     PASS
equivalence_09     PASS
equivalence_10     PASS
equivalence_11     PASS
equivalence_12     PASS
equivalence_mixed  PASS
equivalence_repeated PASS
```
