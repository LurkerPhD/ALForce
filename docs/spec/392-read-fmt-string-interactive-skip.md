# fix: read_fmt_string — 标记交互式 I/O 为 SKIP

## 问题描述

`test/read_fmt_string.f` 使用 `read(5, '(a)')` 从 stdin（单元 5）读取数据，属于交互式 I/O 测试。

```fortran
      program prog
      character buf*2
   10 read(5, '(a)') buf
      write(6, '(3a)') '[', buf, ']'
      if (buf .ne. 'st') goto 10
      end
```

## 修改方案

根据 SKIP 标准，交互式 I/O 测试不做转换。将 `read_fmt_string` 从 DIFF 分类移至黑名单分类，并标注为 SKIP。

原因：
- `read(5, '(a)')` 从 stdin 读取
- 属于交互式 I/O，根据 SKIP 标准跳过
- 与已 blacklist 的 `read_fmt_real`、`read_fmt_slash` 同类

## 变更文件

| 文件 | 变更 |
|------|------|
| `PROGRESS.md` | 将 `read_fmt_string` 从 `[ ]` 标记为 `[x]`，添加说明"从标准输入 READ(5, ...)，交互式 I/O 跳过"；blacklist 黑名单数量不变 |

## 测试结果

测试不需要运行；属于 SKIP 标准覆盖的交互式 I/O 案例。
