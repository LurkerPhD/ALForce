# fix: subroutine_9 — SAVE + PARAMETER inside subroutine with passed 2D array

## 问题描述

`test/subroutine_9.f` 包含一个带有 `SAVE` 属性和 `PARAMETER` 定义的子程序，其数组的第一维由 PARAMETER 常量定义、第二维由形参定义：

```fortran
subroutine sub(n2, nums)
save
parameter(n1=2)
integer nums(n1, n2)
write(6, *) nums
return
end

program prog
dimension nums(2, 3)
call sub(3, nums)
end
```

此案例实际已在现有 pipeline 中 PASS，无需代码修改。

## 修改方案

无代码修改。PROGRESS.md 中该案例未被勾选，属于遗漏。

## 变更文件

| 文件 | 变更 |
|------|------|
| `PROGRESS.md` | 将 `subroutine_9` 从 DIFF 列表移至 PASS 列表，更新统计 |

## 测试结果

```
$ python3 run.py --int8 --real8 --clean subroutine_9
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS subroutine_9
...
```
