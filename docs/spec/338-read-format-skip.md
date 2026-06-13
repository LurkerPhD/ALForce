# Skip: read_format — Interactive I/O with formatted read

## 问题描述

`test/read_format.f` 从标准输入（unit 5）读取数据：

```fortran
program prog
read(5, '(i3)') num
write(6, '(i3)') num + 1
end
```

程序先使用格式 `(i3)` 从 unit 5 读取一个整数，然后将其加 1 后输出。

## 跳过原因

**交互式 I/O**：该程序从 unit 5（stdin）读取数据，属于交互式输入。测试运行器将 `stdin=subprocess.DEVNULL` 传入子进程，无法提供有意义的输入数据来触发正确的格式化读取行为。

由于没有输入数据，程序从 `/dev/null` 读取 EOF 导致运行时崩溃（`forrtl: severe (24): end-of-file during read`），输出为空，无法与转换后的 C++ 输出进行有意义的比较。

## 决策

**SKIP** — 标记为交互式 I/O 限制，不纳入开发范围。

## 影响

- `read_format`：SKIP（交互式 I/O — 从 unit 5 读取数据，测试框架无法提供管道输入）
- 无回归
