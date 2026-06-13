# fix: assumed_shape_array — MODULE CONTAINS 子程序假定形状数组参数重复声明

## 问题描述

`test/assumed_shape_array.f90` 在 MODULE 中定义了三个子程序：
- `sum_arr(a(:))` — 假定形状一维数组参数的函数
- `print_matrix(mat(:,:))` — 假定形状二维数组参数的子例程
- `process_offset(arr(0:))` — 起点不为1的假定形状数组参数的子例程

**C++ 编译错误**：

```
error: conflicting declaration of C function 'void __shape_mod_MOD_print_matrix(void*)'
note: previous declaration 'void __shape_mod_MOD_print_matrix(void*, f2c_integer, f2c_integer)'
error: conflicting declaration of C function 'void __shape_mod_MOD_process_offset(void*)'
note: previous declaration 'void __shape_mod_MOD_process_offset(void*, f2c_integer)'
```

**原因**：生成的 C++ 代码中，同一函数出现两个相互冲突的前置声明：
1. `void __shape_mod_MOD_print_matrix(void* _p_mat, f2c_integer _shape_mat_1, f2c_integer _shape_mat_2);` — 来自 MODULE 内子程序处理（含数组形状维度参数）
2. `void __shape_mod_MOD_print_matrix(void* _p_extra_1);` — 来自跨文件外部子程序声明（仅 void* 参数）

## 修改方案

`deepf2c/codegen/generator.py` 的 `_emit_header_comment` → `file_local_subs` 段：

遍历 MODULE 内子程序时，`print_matrix`、`process_offset` 等子程序名被加入 `_known_subroutines`，但**未加入** `file_local_subs`。后续在生成跨文件外部子程序前置声明时（检查 `_callee_upper not in file_local_subs`），这些名字因不在 `file_local_subs` 中被误判为外部函数，生成了仅带 `void*` 参数的冲突声明。

修复：在 MODULE 内子程序遍历时，同步将子程序名加入 `file_local_subs`。

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/codegen/generator.py` | 在 MODULE contained 子程序遍历块中，将 `sname.upper()` 加入 `file_local_subs` |

## 测试结果

```
python3 run.py assumed_shape_array --fc ifort --cc g++ --int8 --real8 --clean
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS assumed_shape_array
```
