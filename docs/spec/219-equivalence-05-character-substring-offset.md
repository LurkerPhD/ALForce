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

问题有两层：

**1. Parser 层**：`parse_equivalence()` 方法在解析 EQUIVALENCE 变量时，将 `s1(1:1)` 中的 `(1:1)` 当作数组下标处理，产生的 indices 为字符串 `["1:1"]`；没有检测到 `:` 分隔符，因此从未设置 `substr_start` 和 `substr_end` 字段。

```python
# 原 parse_equivalence 输出（错误）：
{"name": "s1", "indices": ["1:1"]}
{"name": "s2", "indices": ["2:2"]}
# 缺少 substr_start / substr_end
```

**2. Generator 层**：`_emit_equivalence_refs` 中共享 raw char buffer 的生成代码将所有变量放在 buffer 偏移 0 处。

```cpp
char f2c_equiv_buf_0[3] = {};
f2c::fstring<3>& s2 = *reinterpret_cast<f2c::fstring<3>*>(f2c_equiv_buf_0);
f2c::fstring<2>& s1 = *reinterpret_cast<f2c::fstring<2>*>(f2c_equiv_buf_0);
```

`_collect_equivalence_info` 中已有解析 `substr_start`/`substr_end` 的逻辑，但因 parser 未设置这些字段，`_equiv_substr_info` 始终为空，偏移量计算退化为默认值 1（无偏移）。

### 影响范围

所有使用 `EQUIVALENCE` 且涉及子串边界（非 `(1:N)` 全串）的场景均受影响。

## 修改策略

### Parser 修复

修改 `parse_equivalence()` 中解析括号内容的逻辑：检测 `idx_tokens` 中是否包含 `:` 分隔符。若包含，则将其解析为字符子串引用，提取 `substr_start` 和 `substr_end`，并清空 `indices`。

修复后 parse 输出：
```python
{"name": "s1", "indices": [], "substr_start": {"__type__": "Literal", "value": "1", "lit_type": "INTEGER"}, "substr_end": {"__type__": "Literal", "value": "1", "lit_type": "INTEGER"}}
{"name": "s2", "indices": [], "substr_start": {"__type__": "Literal", "value": "2", "lit_type": "INTEGER"}, "substr_end": {"__type__": "Literal", "value": "2", "lit_type": "INTEGER"}}
```

### Generator 不变

generator 中已有的 `_collect_equivalence_info` 和 EQUIVALENCE buffer 构建逻辑无需修改——parser 正确设置 `substr_start` 后，`_equiv_substr_info` 被正确填充，偏移量计算自动生效。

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
| `deepf2c/parser/parser.py` | 修改 | `parse_equivalence()` 检测 `:` 分隔符，将 `(1:1)` 解析为字符子串引用，设置 `substr_start`/`substr_end`，清空 `indices` |
| `docs/spec/219-equivalence-05-character-substring-offset.md` | 修改 | 补充 parser 根因分析和修复说明 |
| `PROGRESS.md` | 修改 | equivalence_05 从 `❌ convert失败` 移至 `✅ 已完成`；统计数据更新 |

## 影响范围

- 直接修复：equivalence_05 通过测试
- 间接影响：其他含子串起始偏移 > 1 的 CHARACTER EQUIVALENCE 场景
- 不影响：无子串偏移的 EQUIVALENCE（offset = 0，行为不变）、COMMON-based EQUIVALENCE

## 状态

- [x] equivalence_05 PASS
