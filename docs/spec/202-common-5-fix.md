# common_5: COMMON 块中数组名 "ifeat" 被词法分析器误拆分 + 列表导向输出缺少行回绕

## 问题描述

`test/common_5.f` 包含一个 COMMON 块，其中变量名为 `ifeat` 和 `ifeat2`（以 `if` 开头），
以及列表导向 `PRINT*` 输出数组。

```fortran
subroutine foo
  integer maxfeat,iversion,ifeat,ifeat2
  parameter (maxfeat=3)
  dimension ifeat(maxfeat,2)
  dimension ifeat2(maxfeat,2)
  common/marc_feature/iversion,ifeat,ifeat2
  data ifeat /1,2,3, 4,5,6/
  data ifeat2 /4,5,6,7,8,9/
  print*, iversion , ifeat, ifeat2
  end subroutine
```

原问题:
1. **C++ 编译失败** — 词法分析器将 `ifeat` 拆分为 `if` 关键字 + `eat` 标识符，导致生成错误代码
2. **输出不一致** — 修复词法分析后，C++ 输出缺少列表导向整数的前导空格和行回绕

## 根因分析

### 根因一: 词法分析器 `_find_keyword_split` 误拆分短关键字标识符

`_find_keyword_split()` 对所有长度 ≥ 2 的 Fortran 关键字进行前缀匹配拆分。
`IF`（2 字符）是 Fortran 关键字，`IFEAT` 的前 2 字符匹配 `IF`，剩余 `EAT`
被认为是独立标识符，导致 `ifeat` 被拆分为 `IF` + `eat`。

词法器输出:
```
KEYWORD: 'IF' (col=32)   ← 本应为 IDENTIFIER: ifeat
IDENTIFIER: 'eat' (col=34)
```

### 根因二: 列表导向整数输出缺少前导空格

`F2C_FMT_INTEGER` 在 `-i8` 模式下定义为 `"%21ld"`，输出 21 字符对齐。
但 ifort 的列表导向输出在整数前额外加一个前导空格，形成 22 字符字段。

### 根因三: 列表导向输出缺少行回绕

Fortran 列表导向输出有默认行宽（约 80 字符），超宽自动换行。`write_builder`
中的 `write_one_default()` 未实现行回绕逻辑，导致所有数值挤在一行。

## 修改内容

### 1. `deepf2c/lexer/lexer.py` — 防误拆分短关键字

将 `_find_keyword_split()` 的最小关键字匹配长度从 1 提升到 4：

```python
# 修改前:
for kw_len in range(min(len(upper), 12), 1, -1):

# 修改后:
for kw_len in range(min(len(upper), 12), 4, -1):
```

短关键字（IF、DO、TO、GO、OR、IN 等，2-3 字符）排除在拆分逻辑之外，
因为这些关键字经常作为合法 Fortran 标识符的前缀出现（如 `ifeat`、`iflag`、
`double`、`token`、`order`、`input`）。

### 2. `deepf2c/codegen/generator.py` — 整数列表导向格式加前导空格

在 `_emit_includes()` 中，给 `F2C_FMT_INTEGER` 格式字符串加上前导空格：

```python
# 修改前:
self._emit('#define F2C_FMT_INTEGER "%21ld"')
# 修改后:
self._emit('#define F2C_FMT_INTEGER " %21ld"')
```

与 `common.h` 中的默认值 `" %12d"`（已含前导空格）保持一致，匹配 ifort
列表导向输出的 22 字符整数字段约定。

### 3. `deepf2c/runtime/write.h` — 列表导向行回绕

在 `write_builder` 中新增行回绕逻辑：

- 新增成员变量 `col_pos`（当前列位置）和常量 `line_width = 80`（行宽阈值）
- 在 `write_one_default()` 中增加估计字段宽度及换行检查
- 根据类型计算估计宽度（`f2c_integer` 22 字符、`f2c_real`/`f2c_double` 26 字符等）
- 超宽时输出 `\n` 并重置 `col_pos`，匹配 Fortran 默认行宽行为

## 影响

| 状态 | 说明 |
|------|------|
| `common_5` | FAIL (build) → **PASS** |
| `add_reals` | 无回归 |
| `array_slice` | 无回归 |
| `common_1` ~ `common_4` | 无回归 |

- 词法分析器修改影响所有以 2-3 字符关键字开头的标识符，使之不被误拆分
- 格式前导空格影响所有 `-i8` 模式的列表导向整数输出
- 行回绕影响所有列表导向输出，遵循 Fortran 80 字符默认行宽
