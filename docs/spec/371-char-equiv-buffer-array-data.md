# fix: CHARACTER EQUIVALENCE buffer — array size, alias dims, DATA init — `data_str_arr`

## 问题描述

`test/data_str_arr.f`:

```fortran
       program prog
       character ld*1(3, 2)
       character ls*3(2)
       equivalence(ld, ls)
       data ls /'Yui', 'dFg'/
       write(6, *) ld
       end
```

C++ 输出（修复前）为二进制乱码，因为等价缓冲区只有 3 字节（应为 6 字节），且 DATA 初始化缺失。

## 修改方案

### 问题 1：等价缓冲区大小计算错误

在 `_emit_equivalence_refs`（`deepf2c/codegen/generator.py`）中，缓冲区大小计算只用了每元素字符长度 `cl`，忽略了数组维度。例如 `character*3(2)` 的 `ls` 总大小为 `3*2=6` 字节，但 `cl=3` 只算了 3 字节。

**修改**：添加 `_entry_total_size` 辅助函数，当变量有数组维度时计算 `cl * total_elements`。

### 问题 2：别名数组维度丢失

在构建 `buf_entries` 时，别名条目（`buf_entries.append`）的 `arr_dims` 被硬编码为 `None`，导致即使别名变量有数组维度（如 `character*3(2)` 的 `ls`），也被当作标量发射（`f2c::fstring<3>& ls` 而非 `f2c::fstring<3> (&ls)[2]`）。

**修改**：从 `body_dims` 中查找别名变量的实际维度，传入 `buf_entries`。

### 问题 3：等价变量 DATA 初始化缺失

`data ls /'Yui', 'dFg'/` 的 DATA 语句因目标 `ls` 是简单 Identifier，走 `data_map` 通路。但 `ls` 的声明被 `equiv_names`/`equiv_skip_base` 跳过，导致 DATA 值从未发射。

**修改**：在发射复杂 DATA（ImpliedDo/ArrayRef）的循环中，额外处理简单 Identifier 类型目标——若目标属于等价组，则调 `_emit_data(stmt)` 显式发射 DATA 赋值。

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/codegen/generator.py` (line 2779) | 缓冲区大小计算改为考虑数组总大小 |
| `deepf2c/codegen/generator.py` (line 3827) | 别名条目传入实际数组维度 |
| `deepf2c/codegen/generator.py` (line 4105) | 简单 DATA 目标若为等价变量则发射初始化 |

## 测试结果

```
$ python3 run.py --run diff data_str_arr --fc ifort --int8 --real8 --clean
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS data_str_arr
...
```

ifort PASS，gfortran 编译限制保留黑名单。
