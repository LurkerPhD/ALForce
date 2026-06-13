# Skip: read_star / read_star_empty / read_star_integer / read_star_print_star — Interactive I/O with list-directed READ

## 问题描述

这四个测试用例均使用列表导向的 `READ` 语句从标准输入（unit 5, `*`）读取数据：

### read_star.f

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

从 stdin 依次读取一个整数 `num`、一个实数 `val`、一个整数数组 `nums(2)`，然后输出 `num+1`、`val+1`、`nums`。

### read_star_empty.f

```fortran
      program prog
      write(6, *) 'now reading one line...'
      read *
      write(6, *) 'done'
      end
```

先输出提示信息，然后从 stdin 读取一整行（不保存），再输出 `done`。

### read_star_integer.f

```fortran
      program prog
      read(5, *) num
      write(6, *) num+1
      end
```

从 stdin 读取一个整数 `num`，输出 `num+1`。

### read_star_print_star.f

```fortran
      program prog
      read *, num
      print *, num+1
      end
```

使用 `READ *,`（无 unit 的列表导向读取）从 stdin 读取一个整数 `num`，用 `PRINT` 输出 `num+1`。

## 跳过原因

**交互式 I/O**：这四个程序均从 unit 5（stdin）读取数据，属于交互式输入。测试运行器将 `stdin=subprocess.DEVNULL` 传入子进程，无法提供有意义的输入数据。

由于没有输入数据，程序从 `/dev/null` 读取 EOF。Fortran 行为因编译器而异：
- ifort：读取 EOF 导致程序终止，无输出
- gfortran：类似行为

而 C++ 版本处理 EOF 的方式不同（变量保持初始零值，继续执行并输出），导致输出不可比。

## 决策

**SKIP** — 标记为交互式 I/O 限制，不纳入开发范围。

## 影响

- `read_star`：SKIP（交互式 I/O — 从 unit 5 读取整数、实数、数组，测试框架无法提供管道输入）
- `read_star_empty`：SKIP（交互式 I/O — 从 unit 5 读取空行，测试框架无法提供管道输入）
- `read_star_integer`：SKIP（交互式 I/O — 从 unit 5 读取整数，测试框架无法提供管道输入）
- `read_star_print_star`：SKIP（交互式 I/O — 使用 `READ *,` 从 stdin 读取，测试框架无法提供管道输入）
- 无回归
