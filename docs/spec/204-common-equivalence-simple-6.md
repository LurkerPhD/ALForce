# common_equivalence_simple_6: CHARACTER EQUIVALENCE + COMMON 字符别名正确映射

## 问题描述

`test/common_equivalence_simple_6.f` 包含一个 COMMON 块 `/com/` 中的字符变量 `s3`（`CHARACTER*3` 数组 `(2)`）和 `s8`（`CHARACTER*8`），与多个局部字符变量之间的 EQUIVALENCE 别名链，涉及不同字符长度的混叠：

```fortran
program prog
  character*3 s3(2)
  character*8 s8
  common /com/ s3, s8
  character*6 s6
  equivalence(s3, s6)
  character*2 s2(3)
  equivalence(s3, s2)
  character*4 s4(2)
  equivalence(s8, s4)
  character*8 s8e
  equivalence(s8, s8e)
  character*1 s1(5)
  equivalence(s1, s3(2))
  ...
end
```

各变量共享的内存布局：

| 偏移 | 0    | 1    | 2    | 3    | 4    | 5    | 6    | 7    | 8    | ... |
|------|------|------|------|------|------|------|------|------|------|-----|
| s3   | s3(1)[1] | [2] | [3] | s3(2)[1] | [2] | [3] | -    | -    | -   |
| s6   | s6[1]    | [2] | [3] | [4]      | [5] | [6] | -    | -    | -   |
| s2   | s2(1)[1] | [2] | s2(2)[1] | [2]   | s2(3)[1] | [2] | -    | -    | -   |
| s8   | -        | -   | -   | -        | -   | -   | s8[1] | [2] | ... |
| s4   | -        | -   | -   | -        | -   | -   | s4(1) | —s4(1.5)— | ... |
| s8e  | -        | -   | -   | -        | -   | -   | s8e[1] | [2] | ... |
| s1   | —        | —   | —   | s1[1]    | [2] | [3] | [4]   | [5] | -   |

## 根因分析

C++ 编译失败。生成的代码存在以下问题：

```cpp
// 原本的错误生成:
char& s6 = s3[(1 - 1) - 0];   // ERROR: s3[0] 是 f2c::fstring<3>, 不是 char
char& s8e = s8[(1 - 1) - 0];  // ERROR: s8[0] 是 char&(单字符), 不是完整8字节
char* s1 = &s3[(2 - 1) - 0];  // ERROR: &s3[1] 是 f2c::fstring<3>*, 不是 char*
```

根本原因：`_emit_equivalence_refs()` 中，CHARACTER 类型的 C++ 类型映射使用的是 `_c_type("CHARACTER")` → `"char"`（来自 `FORTRAN_TO_C_TYPE` 表）。但在实际代码生成中，字符变量使用 `f2c::fstring<N>`（模板类）表示，而不是裸 `char`。EQUIVALENCE 别名生成时直接用 `char&` / `char*` 引用 `f2c::fstring<N>` 类型，导致类型不匹配编译错误。

## 修改内容

### `deepf2c/codegen/generator.py` — `_emit_equivalence_refs()`

1. **Pre-scan 阶段增加字符长度收集**：在扫描 Declaration 声明时，记录每个 CHARACTER 变量的字符长度 `char_len`，存入 `var_char_len` 字典。

2. **新增 CHARACTER EQUIVALENCE 特殊处理分支**：在遍历 `equiv_map` 时，检查变量是否为 CHARACTER 类型（`c_type == "char"` 且 `char_len > 0`）且 base 在 COMMON 块中。若是，则：
   - 获取 COMMON 缓冲符号名（如 `com_`）
   - 计算字节偏移量：base 在 COMMON 中的偏移 + (索引 - 1) × 基元素大小
   - 使用 `reinterpret_cast` 从 COMMON 缓冲区创建正确的 `f2c::fstring<N>` 引用/数组

3. **生成的正确代码示例**：

```cpp
// COMMON /com/ (48 bytes)
f2c::fstring<3>(&s3)[2] = *reinterpret_cast<f2c::fstring<3>(*)[2]>(com_ + 0);
f2c::fstring<8>& s8 = *reinterpret_cast<f2c::fstring<8>*>(com_ + 6);

// EQUIVALENCE aliases  — 均从 COMMON 缓冲区 reinterpret_cast
f2c::fstring<1>(&s1)[5] = *reinterpret_cast<f2c::fstring<1>(*)[5]>(com_ + 3);
f2c::fstring<2>(&s2)[3] = *reinterpret_cast<f2c::fstring<2>(*)[3]>(com_ + 0);
f2c::fstring<4>(&s4)[2] = *reinterpret_cast<f2c::fstring<4>(*)[2]>(com_ + 6);
f2c::fstring<6>& s6 = *reinterpret_cast<f2c::fstring<6>*>(com_ + 0);
f2c::fstring<8>& s8e = *reinterpret_cast<f2c::fstring<8>*>(com_ + 6);
```

与 COMMON 变量引用的生成方式（`_emit_common_refs()`）完全一致。

## 验证

```
$ python3 run.py --int8 --real8 --clean common_equivalence_simple_6 --run diff
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS common_equivalence_simple_6
```

## 影响

| 状态 | 说明 |
|------|------|
| `common_equivalence_simple_6` | FAIL (build) → **PASS** |
| 其他 COMMON + EQUIVALENCE 测试 | 无回归（已有同类测试仍 PASS） |
| 非字符 EQUIVALENCE | 不受影响（仅在 `c_type == "char"` 时进入新分支） |
