# fix: function_no_arg — 单函数作为WRITE列表唯一项时内部WRITE被抑制

## 问题描述

`test/function_no_arg.f` 中，主程序通过 `write(6, *) jfun()` 调用无参函数，而 `jfun` 内部也包含 `write(6, *) jfun + 12` 语句。

```fortran
function jfun()
jfun = 56
write(6, *) jfun + 12
end

program prog
write(6, *) ifun()
write(6, *) jfun()
end
```

在 ifort 下，函数内部 WRITE 正常执行（输出 `68`），但 C++ 版本中该行被抑制导致输出缺失：

```
Fortran                        │ C++
34                             │ 34
✗                     68       │ ✗ 
                    56         │                     56
```

## 原因分析

运行时 `write.h` 中的 `f2c_write_depth` 计数器用于检测嵌套 I/O（depth > 1 时抑制），以匹配 ifort 在多条目 I/O 列表中函数内部 WRITE 的抑制行为（如 `write_stmt_1`）。

但 `function_no_arg` 中函数是 WRITE 语句的**唯一**列表项，此时 ifort 会执行函数内部的 WRITE 作为独立 I/O 语句，不应被抑制。深度计数器无法区分这两种场景。

## 修改方案

修改 `deepf2c/codegen/generator.py`，在生成 WRITE 调用链之前，检测 I/O 列表是否只有单个非内建函数调用。若是，将函数调用提取到临时变量中，先执行函数调用再构建 WRITE 链。

**变更前**：
```cpp
f2c::write(6), F2C_ABI_PROC(jfun)();
```

**变更后**：
```cpp
auto _f2c_tmp_N = F2C_ABI_PROC(jfun)();
f2c::write(6), _f2c_tmp_N;
```

这样函数内部的 `f2c::write(6)` 执行时 depth=0→1（非嵌套），I/O 正常输出。而多条目列表（如 `write_stmt_1` 的 `x, f(x)`）不受影响，继续依赖运行时的深度抑制。

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/codegen/generator.py` | 在 write/print I/O 列表处理中，检测单函数调用并提取到临时变量 |

## 测试结果

```
$ python3 run.py function_no_arg --int8 --real8 --clean --fc ifort
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS function_no_arg
```

回归测试（647 tests）：无新回归。
