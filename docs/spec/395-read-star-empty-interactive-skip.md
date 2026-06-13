# fix: read_star_empty — 交互式 I/O，根据 SKIP 标准跳过

## 问题描述

`test/read_star_empty.f` 程序：

```fortran
program prog
write(6, *) 'now reading one line...'
read *
write(6, *) 'done'
end
```

该程序通过 `read *`（标准输入）读取数据，属于交互式 I/O。

测试结果（ifort + g++）：

```
Phase 2: Run Fortran (1 tests)
  ✗ read_star_empty runtime error: forrtl: severe (24): end-of-file during read, unit 5
(若同时测试 read_star_empty 和 read_star_integer 等其他 stdin 案例时，stdin 可能被前序案例消耗)
```

Fortran 运行时因无 stdin 输入崩溃，输出只有 "now reading one line..."。C++ 输出含未定义数据，导致 DIFF。

## 修改方案

根据 SKIP 标准：

> **Interactive I/O** — The Fortran source reads from stdin (`READ *,`, `READ(5,*)` etc.)

`read *` 读取标准输入，属于交互式 I/O，跳过此案例。

1. 从 PROGRESS.md 的 `⚠ 输出不一致` 节移除 `[ ] read_star_empty`
2. 添加到 `⊘ 黑名单` 节，附说明
3. 更新统计表

## 变更文件

| 文件 | 变更 |
|------|------|
| `PROGRESS.md` | 将 `read_star_empty` 从 DIFF 移至黑名单节，更新统计表（DIFF 7→6，黑名单 10→11） |

## 测试结果

不需要测试 — 该案例属于交互式 I/O，跳过。
