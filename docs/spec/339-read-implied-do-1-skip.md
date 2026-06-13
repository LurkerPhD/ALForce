# Skip: read_implied_do_1 — Interactive I/O with implied DO read

## 问题描述

`test/read_implied_do_1.f` 使用隐含 DO 循环从标准输入（unit 5）读取数据：

```fortran
subroutine sub(nums)
dimension nums(*)
read(5, '(2i3)') (nums(i), i=1,2)
end

program prog
dimension nums(2)
call sub(nums)
write(6, '(2i5)') nums(1)*3, nums(2)*4
end
```

程序先用格式 `(2i3)` 从 unit 5 读取两个整数到数组 `nums` 中，然后计算并输出 `nums(1)*3` 和 `nums(2)*4`。

## 跳过原因

**交互式 I/O**：该程序从 unit 5（stdin）读取数据，属于交互式输入。测试运行器将 `stdin=subprocess.DEVNULL` 传入子进程，无法提供有意义的输入数据来触发正确的格式化读取行为。

由于没有输入数据，程序从 `/dev/null` 读取 EOF，变量保持初始零值或未定义，导致写入 `0    0`（C++）或空输出（Fortran 因读取 EOF 终止），无法与转换后的 C++ 输出进行有意义的比较。

## 决策

**SKIP** — 标记为交互式 I/O 限制，不纳入开发范围。

## 影响

- `read_implied_do_1`：SKIP（交互式 I/O — 使用隐含 DO 循环从 unit 5 读取数据，测试框架无法提供管道输入）
- 无回归
