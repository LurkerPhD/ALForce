# 修复：CHARACTER 不同长度 EQUIVALENCE 共享存储

## 概述

修复 `test/equivalence_04.f` 中 `CHARACTER s1*2, s2*3` 经 `EQUIVALENCE(s1, s2)` 后 C++ 输出与 ifort 不一致的问题。根本原因是 `f2c::fstring<N>` 是 `char data_[N]` 结构，当别名（`f2c::fstring<3>`）比基变量（`f2c::fstring<2>`）大时，`reinterpret_cast<fstring<3>*>(&base)` 导致越界写（写 3 字节到 2 字节对象）。

## 测试内容

`equivalence_04.f` 测试以下场景：

- **CHARACTER 不同长度 EQUIVALENCE**：`CHARACTER s1*2, s2*3`，通过 `EQUIVALENCE(s1, s2)` 共享同一起始地址
- **跨长度读写**：先写 `s2='pQr'`（3 字符）再读 `s1`（2 字符），再写 `s1='Ab'`（2 字符）再读 `s2`（3 字符），验证双向别名和存储重叠正确

预期输出（ifort -i8 -r8）：
```
pQ
Abr
```

## 问题分析

### 根因

`runtime/fortran_string.h` 中 `f2c::fstring<N>` 定义为 `char data_[N]`，不同 N 的对象大小不同。`_emit_equivalence_refs` 中非 COMMON 的标量 EQUIVALENCE 使用 `reinterpret_cast<T*>(&base)` 创建别名引用。当基变量 `s1` 是 `f2c::fstring<2>`（2 字节）、别名 `s2` 是 `f2c::fstring<3>`（3 字节）时：

1. `s1` 在栈上分配 2 字节
2. `reinterpret_cast<f2c::fstring<3>*>(&s1)` 将同一地址视为 3 字节对象
3. `s2 = "pQr"` 通过 `memset(data_, ' ', 3)` 清空 3 字节，越界写 1 字节
4. 写 `s1` 时若使用 `f2c::fstring<3>` 则会写 3 字节（space-padded），覆盖不应触及的第 3 字节

### 影响范围

所有包含不同长度 CHARACTER 变量 EQUIVALENCE 的场景均受影响：
- PROGRAM 中的 EQUIVALENCE
- SUBROUTINE/FUNCTION 中的 EQUIVALENCE

## 修改策略

采用**共享 raw char buffer** 策略：为每组长度不同的 CHARACTER EQUIVALENCE 创建独立 char 数组作为底层存储，所有 EQUIVALENCE 成员均通过 `reinterpret_cast` 引用此 buffer。

### 修改明细

| 位置 | 说明 |
|------|------|
| `generator.py` `_emit_program` | 在 `equiv_map` 构建后，扫描 CHARACTER 变量的 char_len，检测长度不同的 EQUIVALENCE 组；为该组生成 buffer ID，将基变量名加入 `equiv_skip_base` 以跳过常规声明 |
| `generator.py` `_emit_program` | `_emit_declaration` 的 `skip_names` 增加 `equiv_skip_base` |
| `generator.py` `_emit_equivalence_refs` | 在循环处理别名前，先检查 `self._equiv_char_buffers`；对每组 buffer 发射 `char buf[N] = {}` + 所有成员的 `f2c::fstring<N>&` 引用；buffer 组成员在后续别名循环中被跳过 |

### 生成的 C++ 代码

```cpp
char f2c_equiv_buf_0[3] = {};
f2c::fstring<3>& s2 = *reinterpret_cast<f2c::fstring<3>*>(f2c_equiv_buf_0);
f2c::fstring<2>& s1 = *reinterpret_cast<f2c::fstring<2>*>(f2c_equiv_buf_0);

s2 = "pQr";
f2c::write(6, "(a)"), s1;
s1 = "Ab";
f2c::write(6, "(a)"), s2;
```

`s1 = "Ab"` 仅写 2 字节到 `f2c::fstring<2>` 的 `data_[2]`，第 3 字节（'r'）保持不变。

## 文件变更

| 文件 | 变更类型 | 说明 |
|------|----------|------|
| `deepf2c/codegen/generator.py` | 修改 | 添加 CHARACTER EQUIVALENCE buffer 策略：检测不同长度组、跳过基变量声明、发射 buffer + 引用 |
| `docs/spec/218-equivalence-04-character-different-length.md` | 新增 | 本文档 |
| `PROGRESS.md` | 修改 | equivalence_04 从 `❌ C++编译失败` 移至 `✅ 已完成`；统计数据更新 |

## 影响范围

- 直接修复：equivalence_04 通过测试
- 间接影响：其他含不同长度 CHARACTER EQUIVALENCE 的测试（场景类似，但具体实现依赖 `_emit_program` 路径；`_emit_subroutine`/`_emit_function` 暂未覆盖）
- 不影响：同长度 CHARACTER EQUIVALENCE、非 CHARACTER EQUIVALENCE、COMMON-based EQUIVALENCE

## 状态

- [x] equivalence_04 PASS
