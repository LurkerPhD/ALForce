# fix: interface_block — INTERFACE block for external procedures

## 问题描述

`test/interface_block.f90` 包含一个 Fortran module 中的 `INTERFACE` 块，用于声明外部子程序和函数接口。案例已在 pipeline 中正确转换，无需实际修改。

Fortran 源码包含：
- Module `iface_mod` 中的 `INTERFACE` 块声明 `external_sub` 和 `external_func`
- 外部子程序和函数的实际定义
- 主程序通过 `use iface_mod` 调用外部过程

## 分析

Pipeline 正确解析了 `INTERFACE` 块结构：
1. Parser 识别 `interface` / `end interface` 块
2. 块内子程序/函数声明被正确解析为 AST 节点
3. Codegen 将 `INTERFACE` 块中的声明作为外部函数原型输出
4. C++ 代码正确调用了外部函数

## 变更文件

无代码变更。该案例已自动通过完整 pipeline。

## 测试结果

```
$ python3 run.py --int8 --real8 --clean interface_block
Phase 1: Convert Fortran → C++ (1 tests)
    [1/1] interface_block ... ✓
Phase 2: CMake configure ...
Phase 3: Build C++ executables (1 tests)
    [1/1] f2c_interface_block_cpp ... ✓
Phase 4: Run & compare (1 tests)
    [1/1] PASS interface_block

Overall: 1 PASS, 0 DIFF, 0 FAIL
```
