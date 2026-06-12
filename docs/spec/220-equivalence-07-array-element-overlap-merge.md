# 修复：CHARACTER 数组元素 EQUIVALENCE 共享 buffer 合并

## 概述

修复 `test/equivalence_07.f` 中 `CHARACTER A*4, B*4, C(2)*3` 经 `EQUIVALENCE (A,C(1)), (B,C(2))` 后 C++ 编译失败的问题。根本原因是当同一数组 `C` 的不同元素分别与不同变量等价时，代码生成器为每个等价对创建了独立的 char buffer，导致变量 `c` 被重复声明，且两个 buffer 间缺少内存重叠。

## 测试内容

`equivalence_07.f` 测试以下场景：

- **数组元素 EQUIVALENCE**：`CHARACTER A*4, B*4, C(2)*3`，`EQUIVALENCE (A,C(1))` 使 `A` 与 `C(1)` 共享存储（`C(1)` 3 字节，`A` 4 字节延伸 1 字节），`EQUIVALENCE (B,C(2))` 使 `B` 与 `C(2)` 共享存储（`C(2)` 3 字节，`B` 4 字节延伸 1 字节）
- **跨元素重叠写入**：写入 `A` 会通过 `C(1)` → `C` 数组的内存连续性影响到 `C(2)` → `B`

Fortran 内存布局：
```
字节: [0]   [1]   [2]   [3]   [4]   [5]   [6]
      A(1)  A(2)  A(3)  A(4)----------
      C(1)  C(1)  C(1)  C(2)  C(2)  C(2)
                        B(1)  B(2)  B(3)  B(4)
```

预期输出（ifort -i8 -r8）：
```
abce
efgh
abc
efg
ijkl
lfgh
ijk
lfg
ijkm
mnop
ijk
mno
```

## 问题分析

### 根因

`_emit_program_body` 中的 char EQUIVALENCE buffer 检测代码为每个 `(alias, base)` 对创建独立的 buffer。对于本例：

1. `EQUIVALENCE (A, C(1))` → 创建 `buf_0[4]`，包含 `A(4)` 和 `C(3)`
2. `EQUIVALENCE (B, C(2))` → 创建 `buf_1[4]`，包含 `B(4)` 和 `C(3)`

两个 buffer 各自声明 `f2c::fstring<3>& c`，导致 C++ 重声明编译错误。且两者独立，`A[3]` 的写入不对 `B` 产生影响，违背 Fortran 语义。

### 影响范围

所有涉及同一数组多个元素分别等价的场景均受影响。

## 修改策略

将共享同一基变量的 char EQUIVALENCE buffer 合并为一个，计算正确的数组元素偏移：

1. **分组**：按基变量名 `bname` 分组，将同一基变量的所有等价对归入一组
2. **偏移计算**：基变量为数组时，偏移 = `(数组索引 - 1) * 元素长度`
3. **buffer 大小**：`max(所有成员的 offset + char_len)`
4. **数组基变量发射**：作为数组引用 `f2c::fstring<N>(&name)[size]` 而非标量引用发射
5. **维度保存**：将基变量的维度信息存入 `_declared_dims`，使 `_expr_str` 将 `c(1)` 正确识别为数组访问

### 修改细节

| 位置 | 说明 |
|------|------|
| `generator.py` `_emit_program_body` 中 EQUIVALENCE buffer 构建 | 将单层循环改为按 `bname` 分组的双层循环；数组基变量偏移 = `(arr_idx - 1) * elem_size`；buffer 条目增加第 4 维 `array_dims` 标识数组基变量 |
| `generator.py` `_emit_equivalence_refs` | 对带 `array_dims` 的条目，生成数组引用 `f2c::fstring<N>(&name)[size]`；保存维度至 `_declared_dims` |

### 算法

对于共享基变量 `bname` 的等价组：
```
for 每个等价对 (alias, base_element):
    if bname 是数组 (C(2)*3):
        arr_idx = base_indices[0]  # 如 C(1) → 1, C(2) → 2
        offset = (arr_idx - 1) * b_cl  # b_cl = 元素字节数
    alias 在 buffer 中的偏移 = offset
    buffer 大小 = max(buffer 大小, offset + a_cl)

if bname 是数组:
    总大小 = 数组元素数 * b_cl
    buffer 大小 = max(buffer 大小, 总大小)
    将 bname 作为数组引用加入 buffer 条目
```

### 生成的 C++ 代码

```cpp
char f2c_equiv_buf_0[7] = {};
f2c::fstring<4>& a = *reinterpret_cast<f2c::fstring<4>*>(f2c_equiv_buf_0);
f2c::fstring<4>& b = *reinterpret_cast<f2c::fstring<4>*>(f2c_equiv_buf_0 + 3);
f2c::fstring<3> (&c)[2] = *reinterpret_cast<f2c::fstring<3>(*)[2]>(f2c_equiv_buf_0);

a = "abcd";
b = "efgh";
f2c::write(6, "(a)"), a;
// ...
f2c::write(6, "(a)"), c[(1 - 1)];
f2c::write(6, "(a)"), c[(2 - 1)];
```

## 文件变更

| 文件 | 变更类型 | 说明 |
|------|----------|------|
| `deepf2c/codegen/generator.py` | 修改 | `_emit_program_body` 中 char EQUIVALENCE buffer 构建改为按基变量分组合并；`_emit_equivalence_refs` 中数组基变量以数组引用发射并保存维度 |
| `docs/spec/220-equivalence-07-array-element-overlap-merge.md` | 新增 | 本文档 |
| `PROGRESS.md` | 修改 | equivalence_07 从 `❌ C++编译失败` 移至 `✅ 已完成`；统计数据更新 |

## 影响范围

- 直接修复：equivalence_07 通过测试
- 间接影响：其他含同一数组多个元素等价的场景（如 `equivalence_09`、`equivalence_mixed`）可能获益
- 不影响：无数组基变量的 EQUIVALENCE（行为不变）、COMMON-based EQUIVALENCE

## 状态

- [x] equivalence_07 PASS
