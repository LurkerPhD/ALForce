# `complex_called` PASS：复数子程序参数传递与运算

## 问题描述

`test/complex_called.f` 测试 Fortran 复数变量作为子程序参数传递，以及在子程序内部进行复数加减运算。原 PROGRESS.md 标记为 **convert失败**。

实际运行 `python3 run.py --int8 --real8 --clean complex_called` 时，全部 5 个 Phase 均通过：

- Phase 1 (Configure) ✓
- Phase 2 (Fortran Build: gfortran) ✓
- Phase 3 (Convert Fortran → C++) ✓
- Phase 4 (C++ Build: g++) ✓
- Phase 5 (Run & compare) **PASS**

## 原因分析

该案例的转换在之前的复数相关修复（如 #150 `complex_basic`、#151 `complex_bug_common_blank_keyword`）中已隐式修复：

1. `COMPLEX` 类型正确映射为 `f2c_dcomplex`（`--real8 --int8` 下）
2. 子程序参数以 `void*` 传递，内部通过 `static_cast<f2c_dcomplex*>` 恢复类型——已在 #149 中修复
3. 复数字面量 `(1.0, 2.0)` 正确解析并生成 `f2c_complex{1.0, 2.0}`
4. 复数加减运算已由 `runtime/common.h` 中的运算符重载支持
5. 复数列表输出已由 `runtime/write.h` 中的 `write_one_fmt` 复数分支支持

## 测试结果

- `complex_called`：从 **convert失败** → **PASS**

## 受影响文件

无代码修改——该案例的 PASS 是之前复数相关修复（#149, #150, #151）的累积效果。
