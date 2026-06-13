# fix: hollerith_repeat — COMMON block DATA with HOLLERITH constant for CHARACTER array

## 问题描述

测试用例 `test/hollerith_repeat.f` 的 C++ 编译和运行已通过，但输出与 ifort 不一致（DIFF）。Fortran 代码如下：

```fortran
subroutine foo
COMMON /IFPX1 / IBD8(100)
character*4 IBD8
DATA IBD8 /100*4H****    /

print*,'|', IBD8(11), '|'
print*,'|', IBD8(33), '|'
print*,'|', IBD8(55), '|'
print*,'|', IBD8(77), '|'
print*,'|', IBD8(99), '|'
end

program main
  call foo
end
```

C++ 编译阶段通过，但输出为 `|  |`（空字符），期望输出为 `|****|`。

## 问题定位

两个独立问题：

### 问题 1: HOLLERITH 常量在 CHARACTER 上下文中被误转为 `f2c::hollerith_to_real`

`_expr_str()` 方法（line ~9604）将所有 `lit_type == "HOLLERITH"` 的 Literal 节点生成为 `f2c::hollerith_to_real("****", 4)`。这在赋值给 REAL 变量时是正确的（位模式解释），但赋值给 CHARACTER 变量时本应是字符串字面量 `"****"`。

4 处 COMMON DATA 初始化代码通过 `self._expr_str(values[i])` 生成值字符串，导致 HOLLERITH 值在 CHARACTER 上下文中被错误地转换为 `f2c::hollerith_to_real(...)`。

### 问题 2: `ftell` 在管道模式下返回 -1，导致 `col_pos` 计算错误

`write_one_default()` 的 `col_pos` 更新逻辑使用 `ftell(fp)` 获取文件位置。当 stdout 被重定向到管道时（`subprocess.run(capture_output=True)`），`ftell` 返回 -1，`col_pos` 保持为 0。这导致后续 `fstring<N>` 输出时，`col_pos == 0` 条件为真，错误地添加了一个额外的空格。

## 修改内容

### 1. `deepf2c/codegen/generator.py` — 添加 `_hollerith_or_char_str()` 方法修复 CHARACTER 上下文

在 `CppGenerator` 类中添加实例方法 `_hollerith_or_char_str(val_node, is_char_context)`：
- 当 `val_node` 是 HOLLERITH Literal 且 `is_char_context` 为 True 时，返回 C++ 字符串字面量 `"****"`
- 否则委托给 `_expr_str()`

同时在 4 处 COMMON DATA 初始化点中，从函数体 Declaration 扫描构建 `_common_char_vars` 集合（而非依赖 `_char_vars`，因为 CHARACTER 声明被 `_merge_declarations` 合并到 COMMON 声明中），并用 `tgt_name in _common_char_vars` 替代 `tgt_name in self._char_vars`。

### 2. `deepf2c/runtime/write.h` — 修复 `ftell` 在管道模式下的 `col_pos` 问题

在 `write_one_default()` 的 `col_pos` 更新逻辑中：
- 为 `char` 类型添加显式的列位置计算
- 跟踪是否使用了 `write_default_nospace_fp`（无空格输出）还是 `write_default_fp`（带空格输出）
- 对于无空格路径：`col_pos += 1`
- 对于带空格路径：`col_pos += 2`

避免依赖 `ftell(fp)`，因为管道模式下 `ftell` 返回 -1。

## 涉及文件

| 文件 | 变更 |
|------|------|
| `deepf2c/codegen/generator.py` | 添加 `_hollerith_or_char_str()` 方法；修改 4 处 COMMON DATA 初始化点，使用 `_common_char_vars` 扫描替代 `_char_vars` |
| `deepf2c/runtime/write.h` | 修复 `write_one_default` 中 `char` 类型的 `col_pos` 计算，使用显式字符计数替代 `ftell` |

## 影响范围

- ✅ `hollerith_repeat` — 原 DIFF → PASS
- ✅ `toreal` — PASS（不变）
- ✅ `hollerith_literal` — PASS（不变）
- ✅ `integer_eq_character` — PASS（不变）
- ✅ `write` — 此前 DIFF → PASS（因 `col_pos` 修复同时修复了其他涉及 char+fstring 混合输出的测试）

## 测试结果

```
Phase 5: Run & compare (1 tests)
    [1/1] PASS hollerith_repeat
```
