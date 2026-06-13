# fix: read_star — 交互式 I/O，根据 SKIP 标准跳过

## 问题描述

`test/read_star.f` 程序：

```fortran
program prog
dimension nums(2)
read(5, *) num
write(6, *) num+1
read(5, *) val
write(6, *) val+1
read(5, *) nums
write(6, *) nums
end
```

该程序三次从 `read(5, *)`（标准输入）读取数据，属于交互式 I/O。

测试结果（ifort + g++）：

```
Phase 2: Run Fortran (1 tests)
  ✗ read_star runtime error: forrtl: severe (24): end-of-file during read, unit 5
```

Fortran 运行时因无 stdin 输入崩溃，输出为空。C++ 输出含未定义数据，导致 DIFF。

## 修改方案

根据 SKIP 标准：

> **Interactive I/O** — The Fortran source reads from stdin (`READ *,`, `READ(5,*)` etc.)

`read(5, *)` 读取标准输入，属于交互式 I/O，跳过此案例。

1. 从 PROGRESS.md 的 `⚠ 输出不一致` 节移除 `[ ] read_star`
2. 添加到 `⊘ 黑名单` 节，附说明

## 变更文件

| 文件 | 变更 |
|------|------|
| `PROGRESS.md` | 将 `read_star` 从 DIFF 移至黑名单节，更新统计表（DIFF 8→7，黑名单 9→10） |

## 测试结果

不需要测试 — 该案例属于交互式 I/O，跳过。
