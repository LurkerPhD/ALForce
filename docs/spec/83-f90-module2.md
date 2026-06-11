# f90_module2: Fortran module with data statement and public default

## 问题描述

`test/f90_module2.f90` 是一个 Fortran 90 free-format 测试案例，包含：
- 模块 `header_mod` 中定义 `PUBLIC` 的整型参数 `a` 和 `DATA` 初始化的变量 `b`
- 模块包含两个子程序 `foo1` 和 `foo2`
- 主程序通过 `use header_mod` 引用模块并调用子程序

## 修复内容

本案例在现有的 pipeline 流程中已可正常通过，无需额外修复。测试通过验证：
- Fortran 模块中 `PUBLIC` 变量的正确转换
- `DATA` 初始化语句的正确处理
- 模块包含子程序的正确生成
- 主程序通过 `use` 语句引用模块后，调用模块子程序的正确转换

## 涉及文件

- `steps/step6_generate.py` — 模块中 `PUBLIC` 变量的声明和导出
- `steps/step3_parse.py` — Fortran 90 free-format 模块解析
- `semantic/analyzer.py` — `use` 语句和模块符号表处理

## 测试验证

```bash
python3 run.py f90_module2 --int8 --real8 --clean
```

预期输出（Fortran 和 C++ 一致）:
```
 foo1           3
 foo2          23
```

## 影响范围

- 新增 PASS: `f90_module2`
- 不影响其他已有测试
