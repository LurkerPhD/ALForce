# fix: equivalence_06 — CHARACTER EQUIVALENCE substring refs with transitive groups

## 问题描述

`test/equivalence_06.f` 包含 CHARACTER 数组的 EQUIVALENCE 语句，包含三种模式：
1. 带子串引用的 EQUIVALENCE：`equivalence(s1(1)(1:1), s2(2)(3:3))`
2. 普通数组 EQUIVALENCE：`equivalence(s3, s1)`
3. 跨长度 EQUIVALENCE：`equivalence(s4, s1)`

三个 EQUIVALENCE 组通过 s1 传递连接，所有变量共享内存但长度不同（s1*2(2)、s2*3(4)、s3*6(2)、s4*12）。

解析阶段失败：parser 无法解析 `s1(1)(1:1)` 语法（数组下标后跟子串引用）。

## 修改方案

### 1. parser 修复 (`deepf2c/parser/parser.py`)

在 `parse_equivalence()` 方法中，解析完数组下标 `s1(1)` 后增加子串检测：
遇到 `(` 时检查是否为子串模式（INTEGER_LIT 后跟 `:`），若是则解析子串起止位置并存储到 equivalence 变量条目的 `substr_start`/`substr_end` 字段。

### 2. codegen 修复 (`deepf2c/codegen/generator.py`)

**a) `_collect_equivalence_info()` 增加子串信息收集**

新增 `self._equiv_substr_info` 字典存储 pair 级别的子串起止信息，用于后续字节偏移计算。

**b) 角色 EQUIVALENCE 缓冲区组合并**

修改 `_handle_program`（及对应的 subroutine/function handler）中的 `char_equiv_groups` 合并逻辑：
- 增加传递连接检测：当一个变量同时是 A 组的 alias 和 B 组的 base 时，合并 A、B 组
- 增加缺失变量补充：扫描原始 EQUIVALENCE 节点，找到因 equiv_map 合并丢失的传递变量（如 s4），添加到缓冲区组

**c) 字节偏移计算**

基于子串起止位置计算正确的字节偏移：
```
base_byte_pos = (base_idx - 1) * base_char_len + (base_substr_start - 1)
alias_byte_pos = (alias_idx - 1) * alias_char_len + (alias_substr_start - 1)
alias_offset = base_byte_pos - alias_byte_pos
```
然后通过 normalize 使最小偏移为 0，所有变量引用正确对齐。

**d) 声明跳过**

将所有缓冲区变量加入 `equiv_skip_base`，避免生成冲突的重复声明。

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/parser/parser.py` | parse_equivalence 中子串引用解析 |
| `deepf2c/codegen/generator.py` | 子串信息收集、角色缓冲区组合并、字节偏移计算、声明跳过 |
| `docs/spec/377-equiv-substr-char-transitive.md` | 本文件 |

## 测试结果

```
[1/1] PASS equivalence_06
```

所有现有 equivalence_01~equivalence_09（ifort）测试均 PASS。
