# fix: save_equivalence_1 — EQUIVALENCE with SAVE in subroutine

## 问题描述

`test/save_equivalence_1.f` 使用 `SAVE` 语句 + `EQUIVALENCE(outside(1), inside(2))`：

```fortran
subroutine sub(num)
integer outside(3)
dimension inside(2)
save
equivalence(outside(1), inside(2))
write(6, *) inside
write(6, *) outside
do i=1,3
  outside(i) = num+i
enddo
write(6, *) inside
write(6, *) outside
write(6, *)
end
```

EQUIVALENCE 约束：`outside(1)` 与 `inside(2)` 共享同一内存位置。需要正确生成指针偏移映射并使 `SAVE` 语义生效。

## 修改方案

已有 pipeline 和 runtime 的 EQUIVALENCE 处理逻辑已能正确生成：

```cpp
static f2c_integer outside[3] = {0};
f2c_integer* inside = outside + -1;  // inside(2) ↔ outside(1)
```

- 指针偏移：`inside = outside + (-1)` 使 `inside[1]`（即 `inside(2)`）与 `outside[0]`（即 `outside(1)`）在同一地址
- `SAVE`：变量声明为 `static` 即保持跨调用状态
- 无需对 pipeline 或 runtime 做任何修改

## 变更文件

| 文件 | 变更 |
|------|------|
| 无 | 无需修改代码，直接 PASS |

## 测试结果

```
$ python3 run.py save_equivalence_1 --int8 --real8 --clean
...
Phase 5: Run & compare (1 tests)
    [1/1] PASS save_equivalence_1
...
```
