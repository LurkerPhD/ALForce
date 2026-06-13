# Skip: read_fmt_slash — Interactive I/O with format slash

## 问题描述

`test/read_fmt_slash.f` 从标准输入（unit 5）读取数据：

```fortran
program prog
read(5, '(i2,i3/i4,i5)') n1, n2, n3, n4
write(6, *) n1, n2, n3, n4
end
```

格式 `(i2,i3/i4,i5)` 中的斜杠 `/` 表示"结束当前记录"（end of record），读取时遇到 `/` 会跳到下一条记录继续读取。

## 跳过原因

**交互式 I/O**：该程序从 unit 5（stdin）读取数据，属于交互式输入。测试运行器将 `stdin=subprocess.DEVNULL` 传入子进程，无法提供有意义的输入数据来触发正确的格式化读取行为。

由于没有输入数据，程序从 `/dev/null` 读取 EOF，变量保持未定义/零值，导致写入空输出，无法与转换后的 C++ 输出进行有意义的比较。

## 决策

**SKIP** — 标记为交互式 I/O 限制，不纳入开发范围。

## 影响

- `read_fmt_slash`：SKIP（交互式 I/O — 从 unit 5 读取数据，测试框架无法提供管道输入）
- 无回归
