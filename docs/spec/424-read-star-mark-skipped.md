# fix: read_star — 标记为黑名单跳过（交互式 I/O）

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

该程序三次从 `read(5, *)`（标准输入 unit 5）读取数据，属于交互式 I/O。

根据 SKIP 标准：
> **Interactive I/O** — The Fortran source reads from stdin (`READ *,`, `READ(5,*)` etc.)

## 当前状态

- `read_star` 已在 `run_blacklist.json` 的 `diff` 列表中
- `read_star` 已位于 PROGRESS.md 的 `⊘ 黑名单` 节，但 checkbox 尚未标记为完成

## 修改方案

将 PROGRESS.md 中的 `[ ] read_star` 改为 `[x] read_star  — 从标准输入 READ(5, *)，交互式 I/O 跳过`。

## 变更文件

| 文件 | 变更 |
|------|------|
| `PROGRESS.md` | 将 `read_star` checkbox 标记为完成，添加跳过说明，更新统计表（无数量变化 — 已在黑名单节） |
| `docs/spec/424-read-star-mark-skipped.md` | 新增本文档 |

## 测试结果

不需要测试 — 该案例属于交互式 I/O，跳过。
