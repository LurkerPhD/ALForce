# character_function_2: 字符函数按值返回

## 问题描述

`test/character_function_2.f` 在 `PROGRESS.md` 中被标记为"输出不一致"（DIFF）。
该测试包含一个返回 `CHARACTER*1` 的函数，以及调用该函数的 `PROGRAM`。

Fortran 代码：

```fortran
function fun(num)
character fun*1
fun = 'x'
if (num .eq. 1) fun = 'y'
end

program prog
external fun
character fun*1
do num=1,2
  write(6, *) fun(num)
enddo
end
```

预期输出为 `y` 和 `x` 各占一行（带 Fortran 默认格式前缀空格）。

## 修复情况

该测试在已有代码生成逻辑中自动通过，无需修改生成器或运行时。

生成的关键 C++ 结构：

1. `fun_` 函数以 `void*` 接收 `_result` 和 `_result_len` 参数，内部用 `char _result_val` 暂存返回值，最后通过 `_ret = _result_val` 写回
2. `main` 中每个调用 `F2C_ABI_PROC(fun)(&_f2c_ret_2, ...)` 传递 `char` 类型的返回值变量
3. `f2c::write(6), _f2c_ret_2;` 输出字符

## 文件变更

- `PROGRESS.md`: 标记 `character_function_2` 为已完成，更新统计表

## 影响状态

- `character_function_2`: `[ ]` → `[x]` (已完成 / DIFF 降至 147)
