# fix: reshape — 支持 Fortran RESHAPE 内建函数

## 问题描述

`reshape.f90` 使用了 Fortran 90 的 `RESHAPE` 内建函数，包
含四种调用方式：

1. 简单 2 参数：`dst = reshape(src, (/2, 3/))`
2. 不同目标形状：`dst2 = reshape(src, (/3, 2/))`
3. 带 PAD 参数：`big = reshape(src2, (/3, 3/), pad=(/0/))`
4. 带 ORDER 参数：`ordered = reshape(src, (/2, 3/), order=(/2, 1/))`

转换时 `step6_generate.py` 因 `_get_arg_temp_decl` 无法处理
`BinaryOp` 节点（关键字参数 `pad=`、`order=` 在 AST 中以此表示）
导致崩溃：

```
TypeError: cannot unpack non-iterable NoneType object
```

此外，`RESHAPE` 未注册到 `FORTRAN_INTRINSIC_TO_C` 映射表，导
致 `_expr_str` 将其当作未知函数，尝试生成 ABI 调用而非内联调用
`f2c::reshape`。

## 修改方案

### 1. 注册 RESHAPE 到内建映射表

在 `deepf2c/ast_nodes.py` 的 `FORTRAN_INTRINSIC_TO_C` 中添加：

```python
"RESHAPE": "f2c::reshape",
```

### 2. 在 _expr_str 中特殊处理 RESHAPE

在 `deepf2c/codegen/generator.py` 的 `_expr_str` 方法中添加
RESHAPE 专用处理。在通用内建查找之前拦截：

- 将第一个参数（SOURCE）转为表达式字符串
- 提取 shape 数组（`(/d1, d2/)` → `d1, d2`）
- 解析关键字参数 `pad=` 和 `order=`（AST 中以 `BinaryOp(op="=")` 
  表示），将其从参数列表中剥离
- 生成 `f2c::reshape(src, d1, d2[, pad][, o1, o2])` 调用

### 3. 运行时增加 reshape 重载

在 `deepf2c/runtime/array_intrinsics.h` 中新增三个重载：

- **`reshape(arr1d, d1, d2, f2c_integer pad)`** — 带 PAD 值
- **`reshape(arr1d, d1, d2, f2c_integer o1, f2c_integer o2)`** — 
  仅 ORDER（无 PAD）
- **`reshape(arr1d, d1, d2, f2c_integer pad, f2c_integer o1, f2c_integer o2)`** — 
  同时含 PAD 和 ORDER

ORDER 参数处理逻辑：Fortran 的 `ORDER=(/o1, o2/)` 指定下标变化
顺序，`o1` 为最快变化维度（对应于 C 内层循环），`o2` 为最慢变化
维度（对应于 C 外层循环）。

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/ast_nodes.py` | `FORTRAN_INTRINSIC_TO_C` 添加 `RESHAPE` 映射 |
| `deepf2c/codegen/generator.py` | `_expr_str` 添加 RESHAPE 特殊处理，解析 shape 数组和关键字参数 |
| `deepf2c/runtime/array_intrinsics.h` | 新增 3 个 reshape 重载：PAD、ORDER、PAD+ORDER |

## 测试结果

```
$ python3 run.py reshape --int8 --real8 --clean
  Phase 1: Convert ... ✓
  Phase 3: Convert ... ✓ reshape
  Phase 4: C++ Build ... ✓ f2c_reshape_cpp
  Phase 5: Compare ...  PASS reshape
```

输出对比全部一致（2×3、3×2、3×3 with PAD、2×3 with ORDER=(/2,1/)）。
