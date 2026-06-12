# 修复：CHARACTER EQUIVALENCE 子串偏移量计算

## 概述

修复 `test/equivalence_05.f` 中 `CHARACTER s1*2, s2*3` 经 `EQUIVALENCE(s1(1:1), s2(2:2))` 后 C++ 输出与 ifort 不一致的问题。根本原因是共享 raw char buffer 策略未考虑子串边界导致的字节偏移：`EQUIVALENCE(s1(1:1), s2(2:2))` 表示 `s1` 的第一个字符与 `s2` 的第二个字符位于同一地址，即 `s1` 应从 buffer 的第 1 字节（而非第 0 字节）开始。

## 测试内容

`equivalence_05.f` 测试以下场景：

- **CHARACTER 子串 EQUIVALENCE**：`CHARACTER s1*2, s2*3`，通过 `EQUIVALENCE(s1(1:1), s2(2:2))` 共享存储，`s1(1:1)` 与 `s2(2:2)` 对齐
- **跨长度+偏移量读写**：先写 `s2='pQr'`（3 字符），再读 `s1`（从 buffer 偏移 1 字节起 2 字符）；再写 `s1='Ab'`（2 字符写入 buffer 偏移 1 字节起），再读 `s2`（3 字符从 buffer 开头起），验证偏移量重叠正确

Fortran 内存布局（等价的）：
```
字节: [0]     [1]            [2]
      s2(1)  s2(2)=s1(1)   s2(3)=s1(2)
```

预期输出（ifort -i8 -r8）：
```
Qr
pAb
```

## 问题分析

### 根因

`_emit_equivalence_refs` 中 EQUIVALENCE 共享 buffer 的生成代码将所有变量放在 buffer 偏移 0 处：

```cpp
char f2c_equiv_buf_0[3] = {};
f2c::fstring<3>& s2 = *reinterpret_cast<f2c::fstring<3>*>(f2c_equiv_buf_0);
f2c::fstring<2>& s1 = *reinterpret_cast<f2c::fstring<2>*>(f2c_equiv_buf_0);
```

但 Fortran 语义要求 `s1(1:1)` 与 `s2(2:2)` 对齐，即：
- `s1` 应覆盖 buffer[1..2]（偏移 1，长度 2）
- `s2` 应覆盖 buffer[0..2]（偏移 0，长度 3）

不加偏移导致：
- `s2 = 'pQr'` → buffer = ['p','Q','r']，`s1` 读到 `['p','Q']` → 输出 `pQ`（应输出 `Qr`）
- `s1 = 'Ab'` → buffer[0..1] = ['A','b']，`s2` = `['A','b','r']` → 输出 `Abr`（应输出 `pAb`）

### 影响范围

所有使用 `EQUIVALENCE` 且涉及子串边界（非 `(1:N)` 全串）的场景均受影响。

## 修改策略

在共享 raw char buffer 的构建和发射代码中，解析等价变量在 EQUIVALENCE 组中的子串起始位置，计算各变量在 buffer 内的实际偏移量。

### 修改细节

| 位置 | 说明 |
|------|------|
| `generator.py` `_collect_equivalence_info` | local-to-local 场景下，将基变量的 indices 存入 equiv_map 的第三个元素（原为固定 `[1]`），供后续偏移量计算使用 |
| `generator.py` `_emit_program` 中 EQUIVALENCE buffer 构建 | 从 equiv_map 提取别名与基变量的 indices，解析子串起始位置 `start`（如 `"2:2"` → 2）；根据约束 `base_offset + (base_start - 1) = alias_offset + (alias_start - 1)` 计算最小非负偏移；将偏移量存入 `_equiv_char_buffers` |
| `generator.py` `_emit_equivalence_refs` | buffer 发射时，对偏移 > 0 的变量生成 `buf + offset` 代码；buffer 大小从 `max(cl)` 改为 `max(offset + cl)` |

### 算法

对于等价组中的两个变量 `base`（子串起始 `bs`）、`alias`（子串起始 `as`）：

```
if as >= bs:
    alias_offset = 0, base_offset = as - bs
else:
    base_offset = 0, alias_offset = bs - as
```

buffer 大小 = `max(base_offset + base_len, alias_offset + alias_len)`

### 生成的 C++ 代码

```cpp
char f2c_equiv_buf_0[3] = {};
f2c::fstring<3>& s2 = *reinterpret_cast<f2c::fstring<3>*>(f2c_equiv_buf_0);
f2c::fstring<2>& s1 = *reinterpret_cast<f2c::fstring<2>*>(f2c_equiv_buf_0 + 1);

s2 = "pQr";
f2c::write(6, "(a)"), s1;
s1 = "Ab";
f2c::write(6, "(a)"), s2;
```

`f2c_equiv_buf_0[3] = {'p', 'Q', 'r'}`，`s1` 从 `buf + 1` 读取 `{'Q', 'r'}` → 输出 `Qr`；`s1 = "Ab"` 写 `{'A', 'b'}` 到 `buf + 1`，`s2` 从 buf 读取 `{'p', 'A', 'b'}` → 输出 `pAb`。

## 文件变更

| 文件 | 变更类型 | 说明 |
|------|----------|------|
| `deepf2c/codegen/generator.py` | 修改 | `_collect_equivalence_info` 保存基变量 indices；EQUIVALENCE buffer 构建阶段解析子串起始并计算偏移；buffer 发射阶段使用 `buf + offset` |
| `docs/spec/219-equivalence-05-character-substring-offset.md` | 新增 | 本文档 |
| `PROGRESS.md` | 修改 | equivalence_05 从 `❌ C++编译失败` 移至 `✅ 已完成`；统计数据更新 |

## 影响范围

- 直接修复：equivalence_05 通过测试
- 间接影响：其他含子串起始偏移 > 1 的 CHARACTER EQUIVALENCE 场景
- 不影响：无子串偏移的 EQUIVALENCE（offset = 0，行为不变）、COMMON-based EQUIVALENCE

## 状态

- [x] equivalence_05 PASS
