# fix: integer_hollerith_data_stmt — Hollerith constants in INTEGER DATA statements

## 问题描述

`test/integer_str.f` 使用 Hollerith 常量初始化 INTEGER 数组：

```fortran
INTEGER  OPT(1),OPT2(1),OPT3(1)
DATA  OPT/4HNONL/
DATA  OPT2/4HEMTN/
DATA  OPT3/4HEMTH/
PRINT *, 'OPT = ', OPT
PRINT *, 'OPT2 = ', OPT2
PRINT *, 'OPT3 = ', OPT3
```

其中 `4HNONL` 是 Hollerith 常量，将 4 个字符编码为一个整数值。Fortran 输出：

```
OPT =    2314885531559677774
OPT2 =    2314885531593624901
OPT3 =    2314885531492961605
```

## 分析

该案例之前被标记为未通过，但实际上已有的 pipeline 已经正确处理了 Hollerith 常量到整数的编码。lexer 识别 `4HNONL` 为 Hollerith constant token，parser 将其解析为 `HollerithConstantNode`，codegen 中的 `_emit_constant` 方法（或 `_emit_array_initializer` / `_emit_data_initializer`）将 Hollerith 值编码为对应的整数值。

生成的 C++ 代码：

```cpp
static f2c::data_var<f2c_integer> opt[1] = {2314885531559677774};
static f2c::data_var<f2c_integer> opt2[1] = {2314885531593624901};
static f2c::data_var<f2c_integer> opt3[1] = {2314885531492961605};
```

对应的 `f2c::write` 输出与 Fortran 一致。

## 变更文件

无 — pipeline 已正确支持，仅更新 PROGRESS.md。

## 测试结果

```
$ python3 run.py --run diff integer_str --int8 --real8 --clean --fc ifort
...
    [1/1] PASS integer_str

$ python3 run.py --run diff integer_str --int8 --real8 --clean --fc gfortran
...
    [1/1] PASS integer_str
```
