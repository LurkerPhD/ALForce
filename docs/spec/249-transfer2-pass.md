# `transfer2.f` — TRANSFER + BTEST + CHARACTER*64 output PASS

## 问题描述

`test/transfer2.f` 使用 `TRANSFER` 将 `REAL` 按位拷贝到 `INTEGER`，
再用 `BTEST` 逐位测试并生成 `CHARACTER*64` 的二进制表示字符串。

TRANSFER 和 BTEST 的内建函数映射和运行时实现已在之前修复，
但生成的 C++ 输出与 ifort 输出不一致。

## 失败原因

Fortran 输出：
```
 REAL number:   3.14159270000000     
 Binary representation: 
 0100000000001001001000011111101101011010011111101101000110010111
```

C++ 输出（修改前）：
```
 REAL number:   3.14159270000000   
 Binary representation: 0100000000001001001000011111101101011010011111101101000110010111
```

差异在于 `CHARACTER*N` 变量在 Fortran 列表导向输出中的换行行为。
在 ifort 中，列表导向输出会在 CHARACTER 变量前根据行宽进行自动换行。
`write.h` 中的行宽估算值错误：`CHARACTER*N` 的 `est` 被硬编码为 `2`（仅估算前导空格），
而实际内容宽度为 `N`（64 字符），导致换行判断失效。

此外，当行首写入 CHARACTER 变量时，若 `prev_char` 为 `true`，
代码会跳过前导空格，但与 Fortran 行为不一致：
Fortran 总是在新记录（行）开始时为 CHARACTER 值输出前导空格。

## 修改方案

### `deepf2c/runtime/write.h` — 修复 CHARACTER*N 行宽估算

两处修改（均在 `write_builder::write_one_default()` 中）：

1. **行宽估算**（`est` 值）：将 `is_fstring` 分支的 `est` 从硬编码 `2` 改为
   `val.len()`（即完整的 `N` 字符宽度），使换行判断能正确触发。

2. **前导空格条件**：将 `is_fstring` 的 separator 条件从
   ```cpp
   if (!prev_char || first)
   ```
   改为
   ```cpp
   if (col_pos == 0 || !prev_char || first)
   ```
   确保在刚换行（`col_pos == 0`）时也输出前导空格，匹配 Fortran 行为。

## 涉及文件

| 文件 | 修改类型 |
|------|----------|
| `deepf2c/runtime/write.h` | 修改 |
| `PROGRESS.md` | 更新（`[x]` 标记 + 统计） |
| `docs/spec/249-transfer2-pass.md` | 新增 |

## 影响

- `transfer2.f`: **C++编译失败 → PASS**
- 其他涉及 `CHARACTER*N` 列表导向输出的测试不受负面影响
  （运行 `--filter character` 和 `--filter common` 全量测试验证，无新增回归）
