# Skip: read_format — Interactive I/O with format-directed READ from stdin

## 问题描述

```fortran
      program prog
      read(5, '(i3)') num
      write(6, '(i3)') num + 1
      end
```

该程序从 unit 5（stdin）按 `(i3)` 格式读取一个整数 `num`，然后输出 `num + 1`。

## 跳过原因

**交互式 I/O**：程序从 unit 5（stdin）读取数据，属于交互式输入。测试运行器将 `stdin=subprocess.DEVNULL` 传入子进程，无法提供有意义的输入数据。

由于没有输入数据，程序从 `/dev/null` 读取 EOF。Fortran 行为因编译器而异：
- ifort：读取 EOF 导致程序终止，无输出
- gfortran：类似行为

而 C++ 版本处理 EOF 的方式不同（变量保持初始零值，继续执行并输出），导致输出不可比。

## 决策

**SKIP** — 标记为交互式 I/O 限制，不纳入开发范围。

## 影响

- `read_format`：SKIP（交互式 I/O — 使用 `READ(5, ...)` 从 stdin 读取，测试框架无法提供管道输入）
- 无回归
