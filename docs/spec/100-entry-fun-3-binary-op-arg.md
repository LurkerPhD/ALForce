# fix: entry_fun_3 — ENTRY function with BinaryOp argument in WRITE statement

## 问题描述

`test/entry_fun_3.f` 包含一个带多个 ENTRY 点的函数 `method_add`，主程序 `prog` 在 `WRITE` 语句中调用其中一个 ENTRY 点 `method_compart_largest(pa, pc, pa*pb)`，其中第三个参数 `pa*pb` 是一个二元表达式（BinaryOp）。

转换失败：
```
File ".../generator.py", line 10192, in _expr_str
    decl, addr = self._get_arg_temp_decl(orig_arg)
TypeError: cannot unpack non-iterable NoneType object
```

`_get_arg_temp_decl` 只处理了 Identifier、Literal、ArrayConstructor 和 UnaryOp 四种节点类型，BinaryOp 节点无对应处理逻辑导致返回 None。

Fortran 源码：
```fortran
write(6, *) method_compart_largest(pa, pc, pa*pb)
```

## 修改方案

在 `deepf2c/codegen/generator.py` 的 `_get_arg_temp_decl` 方法中添加 BinaryOp 节点处理：

1. 在 `_get_arg_temp_decl` 中 UnaryOp 分支之后添加 BinaryOp 分支，调用新的辅助方法 `_resolve_binary_op_type` 确定结果类型
2. 新增 `_resolve_binary_op_type` 方法，递归地根据左右操作数的类型推断 BinaryOp 的 C++ 类型：
   - Literal 根据 lit_type 确定
   - Identifier 查询 `_local_var_types`
   - 嵌套的 UnaryOp/BinaryOp 递归推断
   - FunctionCall 查询已知返回类型
3. 新增 `_get_func_call_type` 方法，查询函数调用的返回类型

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/codegen/generator.py` | `_get_arg_temp_decl` 新增 BinaryOp 分支；新增 `_resolve_binary_op_type` 和 `_get_func_call_type` 方法 |

## 测试结果

```text
Phase 1: Convert Fortran → C++ (1 tests)
    [1/1] entry_fun_3 ... ✓
Phase 3: Build C++ executables (1 tests)
    [1/1] f2c_entry_fun_3_cpp ... ✓
Phase 4: Run & compare (1 tests)
    [1/1] PASS entry_fun_3
```

已 PASS。
