# fix: function_no_arg — 无参函数编译与调用验证

## 问题描述

测试函数声明不带括号/带空括号的情况：

```fortran
function ifun
ifun = 34
end

function jfun()
jfun = 56
write(6, *) jfun + 12
end
```

以及主程序调用时使用 `ifun()` 和 `jfun()` 两种调用形式。

## 验证结果

该案例已通过现有流水线正确转换。ifort 基准输出：

```
34
                    68
                    56
```

C++ 生成代码编译运行后输出与基准一致，PASS。

## 变更文件

无 — 现有 pipeline 已支持。

## 测试结果

```
$ python3 run.py function_no_arg --int8 --real8 --clean --fc ifort
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS function_no_arg
```
