# fix: param_mismatch — 函数被CALL调用时Hollerith参数传递

## 问题描述

`test/param_mismatch.f` 定义了一个整型函数 `mchar(khar)`，但在主程序中使用 `call mchar(4h****)` 以子例程方式调用它（返回值被忽略），并传入 Hollerith 常数 `4h****`。

**gfortran 编译错误**：
```
Error: Global name 'mchar' at (1) is already being used as a FUNCTION at (2)
Warning: Interface mismatch in global procedure 'mchar' at (1): 'mchar' is not a subroutine
```

gfortran 禁止以 `CALL` 调用函数，而 ifort 允许这种用法（忽略返回值）。

**转换正确性**：Hollerith 常数 `4h****` 被正确转换为临时变量传递。由于参数类型为 `void*`，生成的C++代码按位模式传递，ABI兼容。

## 修改方案

本案例无需修改代码。现有pipeline已正确支持：
1. 函数被CALL调用 → 生成 `F2C_ABI_PROC(mchar)(&_f2c_arg_1);` 忽略返回值
2. Hollerith常数作实参 → 生成临时 `f2c_real` 变量并传地址

## 变更文件

无需变更。

## 测试结果

```
python3 run.py param_mismatch --int8 --real8 --clean
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS param_mismatch
```
