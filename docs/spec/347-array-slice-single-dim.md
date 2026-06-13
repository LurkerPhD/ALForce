# fix: slice1 — 一维数组切片 (array section) 的读写支持

## 问题描述

Fortran 支持数组切片语法，例如 `arr(2:4)` 表示取数组第 2 到第 4 个元素，`arr(2:3) = 133` 表示将数组的第 2 到第 3 个元素赋值为 133。

对应的 Fortran 源代码 (test/slice1.f)：

```fortran
program main
implicit none
integer arr(5)

arr = (/1,2,3,4,5/)

write(*,*) arr(2:4)

arr(2:3) = 133

write(*,*) arr

end
```

预期输出：
```
           2                     3                     4
           1                   133                   133
           4                     5
```

## 修改方案

该项目已经在 `codegen/generator.py` 中实现了对数组切片的完整支持：
- `write(*,*) arr(2:4)` 在 I/O 写表达式中处理 ArrayRef 的 range 索引，展开为循环依次写入每个元素
- `arr(2:3) = 133` 在赋值表达式中检测 range 索引，生成展开循环或 `std::copy` 逐元素赋值

`test/slice1.f` 是一维数组切片的基本测试，无需额外修改。

## 变更文件

无 — 现有实现已正确处理一维数组切片。

## 测试结果

```
$ python3 run.py --int8 --real8 --clean slice1
...
Phase 5: Compare ──── 1/1 PASS slice1
...
```
