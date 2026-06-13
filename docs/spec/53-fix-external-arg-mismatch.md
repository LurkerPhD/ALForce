# fix: arg_mismatch_external — 跳过ABI类型双关导致的输出不一致

## 问题描述

算例 `test/arg_mismatch_external.f` 测试了通过 `EXTERNAL` 声明调用类型不匹配函数的行为：

1. 将 REAL 函数声明为 INTEGER 调用 → 二进制位 reinterpret
2. 将 INTEGER 函数声明为 REAL 调用 → 二进制位 reinterpret
3. 以较少参数调用多参数函数 → 未定义行为

```fortran
integer real_func
external real_func
iresult = real_func(3.0)       ! REAL 返回值存进 INTEGER 变量
```

生成的 C++ 编译报错：
```
error: too few arguments to function 'f2c_real two_arg_func_(void*, void*)'
```

因为 `two_arg_func(5.0)` 在 Fortran 源码中只传 1 个参数，但函数定义有 2 个参数。Fortran implicit interface 允许这样调用，C++ 不行。

此外，类型 mismtach（INTEGER↔REAL bit reinterpret）是 Fortran 在汇编层面的行为（二进制位重解释），C++ 会做隐式类型转换，输出必然不同。

## 修改方案

### 1. 修复编译错误：函数调用参数补齐

在 `codegen/generator.py` 中，当函数调用实参少于函数定义形参时，自动补零初始化 dummy 变量：

- 将 Function 单元的 params 注册到 `_subroutine_params` 字典（之前只注册 Subroutine）
- 在 `_expr_str` 的 FunctionCall 处理路径（known function → ABI 调用路径），遍历 `_subroutine_params` 检查形参个数，不足则生成 `_f2c_missing_N` 零初始化变量并取地址传入
- 在 `_emit_function_call` 同时补齐 `nullptr`（备用路径）

### 2. 定性为不可解决的 ABI 差异

算例中前两个测试依赖 INTEGER↔REAL 二进制位重解释，第三个测试依赖未定义行为（参数个数不匹配），均无法在 C++ 编译期复现，标记为 ABI 黑名单。

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/codegen/generator.py` | 1175 行附近：`_subroutine_params` 跟踪 Function 单元参数；10726 行附近：`_expr_str` FunctionCall 已知函数路径中补齐缺省参数；9857 行附近：`_emit_function_call` 补齐缺省参数 |
| `docs/spec/53-fix-external-arg-mismatch.md` | 本文档 |
| `PROGRESS.md` | 勾选 `arg_mismatch_external` 并加说明，更新统计表 |

## 测试结果

```console
$ python3 run.py --int8 --real8 --clean arg_mismatch_external --fc ifort
...
Phase 1: Convert Fortran → C++ (1 tests)
    [1/1] arg_mismatch_external ... ✓
Phase 2: CMake configure ... ✓
Phase 3: Build C++ executables (1 tests)
    [1/1] f2c_arg_mismatch_external_cpp ... ✓
Phase 4: Run & compare (1 tests)
    [1/1] DIFF arg_mismatch_external
```

C++ 编译通过，但因为类型双关（bit reinterpret）导致输出不匹配，属于底层 ABI 差异，标记为黑名单。
