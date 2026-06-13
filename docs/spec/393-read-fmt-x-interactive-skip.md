# fix: read_fmt_x — 标记交互式 I/O 为 SKIP

## 问题描述

`test/read_fmt_x.f` 使用 `read(5, '(a2,3x,a3)')` 从 stdin（单元 5）读取数据，属于交互式 I/O 测试。

```fortran
      program prog
      character buf2*2, buf3*3
   10 read(5, '(a2,3x,a3)') buf2, buf3
      write(6, '(5a)') '[', buf2, '][', buf3, ']'
      if (buf2 .ne. ' ') goto 10
      end
```

## 修改方案

根据 SKIP 标准，交互式 I/O 测试不做转换。将 `read_fmt_x` 从 DIFF 分类移至黑名单分类，并标注为 SKIP。

原因：
- `read(5, '(a2,3x,a3)')` 从 stdin 读取
- 属于交互式 I/O，根据 SKIP 标准跳过
- 与已 blacklist 的 `read_fmt_real`、`read_fmt_slash`、`read_fmt_string` 同类

## 变更文件

| 文件 | 变更 |
|------|------|
| `PROGRESS.md` | DIFF 数 11→10，黑名单数 6→7；将 `read_fmt_x` 从 ⚠ 输出不一致移到 ⊘ 黑名单 |

## 测试结果

测试不需要运行；属于 SKIP 标准覆盖的交互式 I/O 案例。
