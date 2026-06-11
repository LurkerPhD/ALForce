# Fix: Parse blank COMMON `//` syntax

## 问题

Fortran `COMMON // nums(2)` 使用空白 COMMON（`//`）语法。
词法分析器将 `//` 识别为单运算符 token（`OPERATOR "//"`），
但 `parse_common` 中仅检查 `OPERATOR "/"` 单斜杠路径，
导致空白 COMMON 无法识别。`nums(2)` 不会被解析为 COMMON 变量，
而是作为普通赋值语句处理，产生编译错误。

## 修复

在 `parse_common` 中新增 `elif` 分支处理 `OPERATOR "//"`：

```python
elif self.match(TokenKind.OPERATOR, "//"):
    # Blank COMMON: common // name
    self.advance()
    common_name = ""  # blank COMMON
```

## 影响

- New PASS: `commonymous`
