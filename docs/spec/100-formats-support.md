# fix: formats — L format default width for ifort compatibility

## 问题描述

测试 `test/formats.f` 是一个综合格式测试，涵盖 A/D/E/F/G/H/I/L/Z/X/Slash/Colon/Dollar/P/Group 等多种 Fortran 格式描述符。

其中 `(l)` 和 `(2l)` 格式（L 格式，无显式宽度）在 ifort 中使用默认宽度 2（输出 ` F`、` T F`），但代码中默认宽度为 1（输出 `F`、`TF`），导致 C++ 输出与 ifort 输出不一致。

测试输出对比：
```
Fortran                        │ C++
─────────────────────────────────────────────────────
  F                            │ F
  T F                          │ TF
```

其他格式（A/D/E/F/G/H/I/Z/X/Slash/Colon/Dollar/P/Group）已正确实现。

## 修改方案

在 `deepf2c/runtime/write.h` 中修改 L 格式的默认宽度：当格式字符串中没有指定宽度时，ifort 使用宽度 2，gfortran 使用宽度 1。使用 `F2C_COMPILER_IFORT` 条件编译来适配两个编译器。

## 变更文件

| 文件 | 修改内容 |
|------|----------|
| `deepf2c/runtime/write.h` | L 格式默认宽度改为编译器条件：ifort=2，gfortran=1 |

## 测试结果

```bash
$ python3 run.py formats --int8 --real8 --clean --fc ifort --compare-mode live

Phase 5: Run & compare (1 tests)
    [1/1] PASS formats

$ python3 run.py formats --int8 --real8 --clean --fc gfortran --compare-mode live

Phase 5: Run & compare (1 tests)
    [1/1] PASS formats
```

两编译器全部 PASS
