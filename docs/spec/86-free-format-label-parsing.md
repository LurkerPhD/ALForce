# Fix: `f90_no_head_space` — Free-Format Label Parsing for INTEGER_LIT Tokens

## 问题描述

`test/f90_no_head_space.f90` 是一个 F90 自由格式文件，包含带语句标号的行（如 `10 print*,"b<3"` 和 `20 print*,"b>=3"`），这些标号被 `GOTO` 语句引用。

转化后的 C++ 代码包含 `goto label_10;` 和 `goto label_20;`，但缺少相应的标号定义 `label_10:` 和 `label_20:`，导致 C++ 编译失败：

```
error: label 'label_10' used but not defined
error: label 'label_20' used but not defined
```

根因：词法分析器仅在定式格式（`TokenKind.LABEL`）中产生 LABEL token，在自由格式中行首的数字被词法分析为 `INTEGER_LIT`，而解析器仅在`_parse_remaining_into_body`、`_parse_do_body`、`parse()` 中检查 `TokenKind.LABEL`，不处理 `INTEGER_LIT` 作为语句标号。

## 修复方案

### 修改文件：`deepf2c/parser/parser.py`

在解析器所有检查语句标号的位置，将条件从 `self.peek().kind == TokenKind.LABEL` 扩展为 `self.peek().kind in (TokenKind.LABEL, TokenKind.INTEGER_LIT)`。

涉及以下 4 个位置：

1. `parse()` — 顶层解析循环（L99）
2. `_parse_remaining_into_body()` — 子程序/函数体解析（L267）
3. `_parse_do_body()` — DO 循环体解析（L300）
4. `parse_module()` — MODULE 体解析（L708）

## 影响范围

- 仅影响自由格式（`.f90`/`.f95`/`.f03`/`.f08`）文件中的语句标号解析
- 定式格式（`.f`/`.for`/`.f77`）不受影响，原有 `LABEL` token 逻辑继续工作
- 不会误解析表达式中的 `INTEGER_LIT`，因为这些检查仅出现在语句级别的解析循环中（位于 `skip_eol()` 之后）
