# COMMON block 标量变量取地址修复

## 问题描述

在生成的 C++ 代码中，COMMON block 中的标量变量被声明为 `common_ref<T>` 类型。当这些变量作为参数传递给 Fortran 子程序时（例如 `CALL READ(CSTM, ...)`），生成的代码使用 `&cstm` 获取地址。但 `&cstm` 返回的是 `common_ref<f2c_integer>` 结构体的地址，而不是底层整数值的地址。

这导致：
1. Fortran 函数写入错误的内存位置（栈上 common_ref 结构体，而非 COMMON block 存储）
2. `common_ref` 内部的指针成员被覆盖损坏
3. COMMON block 数据永远不会被正确更新

## 影响范围

所有 COMMON block 中标量变量的取地址操作。在 NASTRAN-95 中，涉及：
- `COMMON /LOADX/ CSTM` — 文件句柄变量
- `COMMON /TRANX/ NSYS, TYSYS` — 坐标系参数
- 以及其他 COMMON block 标量

## 复现条件

生成的 C++ 代码中有 `common_ref<T>` 变量被 `&` 运算符取地址。

## 修改文件

### `src/codegen/generator.py`

1. 新增 `_addr_of_var()` 方法：对 `common_ref<T>` 类型变量生成 `&static_cast<T&>(varname)` 表达式，对其他类型保持 `&varname`

2. `_emit_common_refs()`：标量 COMMON 变量注册声明后，也将其类型添加到 `_local_var_types`，使得 `_emit_call` 能正确识别 `common_ref` 变量

3. `_emit_call()` 中的所有取地址路径：在 unknown-subroutine 路径、known-subroutine 路径的 scalar 分支、type-mismatch 分支、fallthrough 分支以及 `_get_arg_temp_decl` 方法中，都添加了对 `common_ref` 类型的检测和处理

## 验证方法

```bash
pypy3 run.py gap_common_ref --int8  # 应在修复后 PASS
pypy3 run.py --int8                 # 全量回归，仅 gap_basglb 已知失败
```
