# 166. 支持 Fortran 关键字用作变量名

## 问题描述

`test/identifier_prefix.f` 测试用例使用 `implicit integer (a-z)` 将所有以 a-z 开头的标识符声明为整型变量。Fortran 语言中关键字不是保留字，因此 `if`、`do`、`goto`、`return`、`else`、`case`、`and`、`not` 等关键字都可以作为变量名使用。

转换过程中遇到两个问题：

1. **Parser 将关键字识别为语句而非变量** — 解析器遇到 `if = goto + 58` 时进入 `parse_if()`，期望遇到 `(` 却遇到了 `=`，导致 ParseError。
2. **C++ 关键字冲突** — 生成的 C++ 代码中变量名为 `and`、`case`、`do`、`template` 等 C++ 保留字，导致编译失败。

## 修改内容

### 1. `deepf2c/parser/parser.py`

在 `parse_statement()` 方法中，在具体关键字的 elif 分支之前添加通用检查：如果关键字后面紧跟 `=` 操作符，则将其视为赋值语句（变量名），路由到 `parse_assignment_or_call()`。

```python
# Fortran allows keywords as variable names (e.g., `if = expr` with implicit typing).
# If a keyword is immediately followed by `=`, treat it as an assignment.
saved = self.pos
self.advance()  # peek past the keyword to check what follows
after_keyword = self.peek() if self.pos < len(self.tokens) else None
self.pos = saved
if after_keyword and after_keyword.kind == TokenKind.OPERATOR and after_keyword.value == "=":
    return self.parse_assignment_or_call()
```

### 2. `deepf2c/codegen/generator.py`

- 在 `CXX_KEYWORDS` 集合中添加缺失的 `"wchar_t"`
- 修复隐式变量声明（`implicit integer (a-z)` 场景）中的多个 `_emit` 调用：使用 `_safe_ident(vlow)` 替代 bare `{vlow}`
- 修复 `_emit_declaration()` 中 PARAMETER 声明的 `_emit` 调用：使用 `_safe_ident(vlow)` 
- 修复 `_emit_common_refs()` 中 COMMON 块变量引用的 `_emit` 调用：使用 `_safe_ident(vn)`

### 3. `deepf2c/runtime/intrinsics.h`

修复 `pow(int, f2c_integer)` 重载与 `pow(f2c_integer, f2c_integer)` 的冲突。当 `f2c_integer` = `int32_t` = `int` 时（默认 32 位），两个重载签名相同。使用 `#ifdef F2C_INTEGER_IS_I8` 保护，仅在 8 字节整数模式下生效。

## 影响

- `test/identifier_prefix.f`: 从 `convert失败` → `✅ 已完成 (PASS)`
- 所有使用 Fortran 关键字作为变量名的代码均能正确转换
- 其他测试不受影响（`= 跟在关键字后面` 的模式不会对合法的 Fortran 语句造成误判）
